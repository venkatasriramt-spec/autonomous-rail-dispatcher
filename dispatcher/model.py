"""
dispatcher/model.py
Entity-Attention Actor-Critic (PyTorch) for topology-agnostic multi-train dispatching.
Architecture:
  1. Ego Encoder (MLP + LayerNorm + SiLU)
  2. Ego-to-Neighbor Cross-Attention (attends over up to K nearby/conflicting trains)
  3. Fleet Coordination Self-Attention (attends across all active trains in decision batch)
  4. Factored Masked Policy Heads:
     - Candidate Route Option Scorer (scores each route option using its physical features + train embedding)
     - Hold Duration Categorical Head (masked)
     - Speed Pacing Categorical Head (masked)
  5. Per-Train + Pooled Centralized Value Critic
"""

from typing import Dict, Optional, Tuple
import torch
import torch.nn as nn
import torch.nn.functional as F

from .features import EGO_DIM, NEIGHBOR_DIM, OPT_DIM
from .sim_adapter import HOLD_OPTIONS_SEC, NUM_ROUTE_OPTIONS, SPEED_RATIOS


def _masked_logits(logits: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    """Applies boolean action mask safely (ensuring at least 1 valid logit)."""
    safe_mask = mask.bool()
    # Fallback if a row happens to be all-False (e.g., padded train slots)
    no_valid = ~safe_mask.any(dim=-1, keepdim=True)
    safe_mask = safe_mask | no_valid
    return logits.masked_fill(~safe_mask, -1e9)


class EntityAttentionActorCritic(nn.Module):
    def __init__(
        self,
        ego_dim: int = EGO_DIM,
        neighbor_dim: int = NEIGHBOR_DIM,
        opt_dim: int = OPT_DIM,
        d_model: int = 128,
        n_heads: int = 4,
    ) -> None:
        super().__init__()
        self.d_model = d_model

        self.ego_net = nn.Sequential(
            nn.Linear(ego_dim, d_model),
            nn.LayerNorm(d_model),
            nn.SiLU(),
            nn.Linear(d_model, d_model),
            nn.LayerNorm(d_model),
            nn.SiLU(),
        )
        self.nb_net = nn.Sequential(
            nn.Linear(neighbor_dim, d_model),
            nn.LayerNorm(d_model),
            nn.SiLU(),
        )

        # Train-to-Neighbor cross-attention
        self.nb_attn = nn.MultiheadAttention(embed_dim=d_model, num_heads=n_heads, batch_first=True)
        self.nb_norm = nn.LayerNorm(d_model)

        # Fleet-level train-to-train coordination self-attention
        self.fleet_attn = nn.MultiheadAttention(embed_dim=d_model, num_heads=n_heads, batch_first=True)
        self.fleet_norm = nn.LayerNorm(d_model)
        self.fleet_ff = nn.Sequential(
            nn.Linear(d_model, d_model * 2),
            nn.SiLU(),
            nn.Linear(d_model * 2, d_model),
        )
        self.ff_norm = nn.LayerNorm(d_model)

        # Candidate Route Option Scorer
        self.opt_net = nn.Sequential(
            nn.Linear(opt_dim, 64),
            nn.SiLU(),
        )
        self.route_scorer = nn.Sequential(
            nn.Linear(d_model + 64, 64),
            nn.SiLU(),
            nn.Linear(64, 1),
        )

        # Hold & Speed Pacing Heads
        self.hold_head = nn.Sequential(
            nn.Linear(d_model, 64),
            nn.SiLU(),
            nn.Linear(64, len(HOLD_OPTIONS_SEC)),
        )
        self.speed_head = nn.Sequential(
            nn.Linear(d_model, 64),
            nn.SiLU(),
            nn.Linear(64, len(SPEED_RATIOS)),
        )

        # Per-train + Fleet-pooled Value Critic
        self.value_head = nn.Sequential(
            nn.Linear(d_model * 2, 128),
            nn.SiLU(),
            nn.Linear(128, 1),
        )

    def encode(
        self,
        ego: torch.Tensor,           # (B, N, EGO_DIM)
        neighbors: torch.Tensor,     # (B, N, K, NEIGHBOR_DIM)
        neighbor_mask: torch.Tensor, # (B, N, K) bool
        train_mask: torch.Tensor,    # (B, N) bool
    ) -> torch.Tensor:
        B, N, K, _ = neighbors.shape
        h_ego = self.ego_net(ego)  # (B, N, D)

        # 1. Neighbor Cross-Attention per train
        q = h_ego.reshape(B * N, 1, self.d_model)
        kv = self.nb_net(neighbors.reshape(B * N, K, -1))
        nb_m = neighbor_mask.reshape(B * N, K)
        has_nb = nb_m.any(dim=-1)  # (B*N,)

        ctx = torch.zeros_like(q)
        if has_nb.any():
            q_act = q[has_nb]
            kv_act = kv[has_nb]
            kpm_act = ~nb_m[has_nb]
            attn_out, _ = self.nb_attn(q_act, kv_act, kv_act, key_padding_mask=kpm_act, need_weights=False)
            ctx[has_nb] = attn_out
        h = self.nb_norm(h_ego + ctx.reshape(B, N, self.d_model))

        # 2. Fleet Self-Attention across active trains
        has_tr = train_mask.any(dim=-1)
        fleet_out = torch.zeros_like(h)
        if has_tr.any():
            h_act = h[has_tr]
            tr_kpm = ~train_mask[has_tr]
            f_out, _ = self.fleet_attn(h_act, h_act, h_act, key_padding_mask=tr_kpm, need_weights=False)
            fleet_out[has_tr] = f_out
        h = self.fleet_norm(h + fleet_out)
        h = self.ff_norm(h + self.fleet_ff(h))
        return h

    def forward(
        self, obs: Dict[str, torch.Tensor]
    ) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        """
        Returns (route_logits, hold_logits, speed_logits, values)
          route_logits: (B, N, 4)
          hold_logits:  (B, N, 3)
          speed_logits: (B, N, 4)
          values:       (B, N)
        """
        ego = obs["ego"]
        neighbors = obs["neighbors"]
        neighbor_mask = obs["neighbor_mask"]
        route_opts = obs["route_opts"]
        route_mask = obs["route_mask"]
        hold_mask = obs["hold_mask"]
        speed_mask = obs["speed_mask"]
        train_mask = obs["train_mask"]

        h = self.encode(ego, neighbors, neighbor_mask, train_mask)  # (B, N, D)

        # Route option scoring
        opt_emb = self.opt_net(route_opts)  # (B, N, 4, 64)
        h_exp = h.unsqueeze(2).expand(-1, -1, NUM_ROUTE_OPTIONS, -1)
        route_logits = self.route_scorer(torch.cat([h_exp, opt_emb], dim=-1)).squeeze(-1)
        route_logits = _masked_logits(route_logits, route_mask)

        hold_logits = _masked_logits(self.hold_head(h), hold_mask)
        speed_logits = _masked_logits(self.speed_head(h), speed_mask)

        # Pooled fleet context for value estimation
        tm_f = train_mask.float().unsqueeze(-1)
        denom = tm_f.sum(dim=1, keepdim=True).clamp(min=1.0)
        h_pool = (h * tm_f).sum(dim=1, keepdim=True) / denom
        h_pool_exp = h_pool.expand_as(h)
        values = self.value_head(torch.cat([h, h_pool_exp], dim=-1)).squeeze(-1)
        return route_logits, hold_logits, speed_logits, values

    @torch.no_grad()
    def act_deterministic(
        self, obs: Dict[str, torch.Tensor]
    ) -> torch.Tensor:
        r_log, h_log, s_log, _ = self.forward(obs)
        return torch.stack([r_log.argmax(dim=-1), h_log.argmax(dim=-1), s_log.argmax(dim=-1)], dim=-1)

    def sample_and_eval(
        self,
        obs: Dict[str, torch.Tensor],
        actions: Optional[torch.Tensor] = None,
    ) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        """
        If `actions` is None, samples actions and returns (actions, log_prob, entropy, values).
        If `actions` is provided, evaluates log_prob, entropy, values for PPO update.
        """
        r_log, h_log, s_log, values = self.forward(obs)
        d_r = torch.distributions.Categorical(logits=r_log)
        d_h = torch.distributions.Categorical(logits=h_log)
        d_s = torch.distributions.Categorical(logits=s_log)

        if actions is None:
            a_r = d_r.sample()
            a_h = d_h.sample()
            a_s = d_s.sample()
            actions = torch.stack([a_r, a_h, a_s], dim=-1)
        else:
            a_r = actions[..., 0]
            a_h = actions[..., 1]
            a_s = actions[..., 2]

        log_prob = d_r.log_prob(a_r) + d_h.log_prob(a_h) + d_s.log_prob(a_s)
        entropy = d_r.entropy() + d_h.entropy() + d_s.entropy()
        return actions, log_prob, entropy, values
