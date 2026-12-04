"""
trains/sim/interlocking.py
Block, bidirectional resource, and switch conflict-group interlocking controller.
Guarantees mutual exclusion over shared physical track resources.
"""

from typing import Dict, Iterable, Optional, Set

from .network_graph import RailGraph


class InterlockingController:
    """Manages atomic reservations of signal blocks and shared bidirectional track resources."""

    def __init__(self, graph: RailGraph) -> None:
        self.graph = graph
        self.block_owner: Dict[str, str] = {}
        self.resource_owner: Dict[str, str] = {}
        self.conflict_owner: Dict[str, str] = {}
        self.train_blocks: Dict[str, Set[str]] = {}
        self.train_block_cgs: Dict[str, Dict[str, Set[str]]] = {}

    def can_reserve_block(
        self,
        train_id: str,
        block_id: str,
        conflict_groups: Iterable[str] = (),
    ) -> bool:
        b = self.graph.blocks_by_id.get(block_id)
        if b is None:
            return False
        cur_b = self.block_owner.get(block_id)
        if cur_b is not None and cur_b != train_id:
            return False
        res_id = b.get("resource_id") or block_id
        cur_r = self.resource_owner.get(res_id)
        if cur_r is not None and cur_r != train_id:
            return False
        for cg in conflict_groups:
            if not cg:
                continue
            cur_cg = self.conflict_owner.get(cg)
            if cur_cg is not None and cur_cg != train_id:
                return False
        # Verify all edges in block are still active/routable
        for eid in b["edge_ids"]:
            e = self.graph.edges.get(eid)
            if e is None or not e.get("routable", True) or not e.get("active", True):
                return False
        return True

    def reserve_block(
        self,
        train_id: str,
        block_id: str,
        conflict_groups: Iterable[str] = (),
    ) -> bool:
        if not self.can_reserve_block(train_id, block_id, conflict_groups):
            return False
        b = self.graph.blocks_by_id[block_id]
        res_id = b.get("resource_id") or block_id
        self.block_owner[block_id] = train_id
        self.resource_owner[res_id] = train_id
        clean_cgs = {cg for cg in conflict_groups if cg}
        for cg in clean_cgs:
            self.conflict_owner[cg] = train_id
        self.train_blocks.setdefault(train_id, set()).add(block_id)
        if clean_cgs:
            self.train_block_cgs.setdefault(train_id, {}).setdefault(block_id, set()).update(clean_cgs)
        return True

    def release_block(self, train_id: str, block_id: str) -> None:
        if self.block_owner.get(block_id) != train_id:
            return
        del self.block_owner[block_id]
        b = self.graph.blocks_by_id.get(block_id)
        if b is not None:
            res_id = b.get("resource_id") or block_id
            # Only release shared resource if no other block owned by train_id uses it
            still_uses_res = any(
                (self.graph.blocks_by_id[ob].get("resource_id") or ob) == res_id
                for ob in self.train_blocks.get(train_id, ())
                if ob != block_id and ob in self.graph.blocks_by_id
            )
            if not still_uses_res and self.resource_owner.get(res_id) == train_id:
                del self.resource_owner[res_id]

        t_cgs = self.train_block_cgs.get(train_id)
        if t_cgs and block_id in t_cgs:
            released_cgs = t_cgs.pop(block_id)
            for cg in released_cgs:
                if not any(cg in other_cgs for other_cgs in t_cgs.values()):
                    if self.conflict_owner.get(cg) == train_id:
                        del self.conflict_owner[cg]
            if not t_cgs:
                del self.train_block_cgs[train_id]

        if block_id in self.train_blocks.get(train_id, ()):
            self.train_blocks[train_id].discard(block_id)
            if not self.train_blocks[train_id]:
                del self.train_blocks[train_id]

    def release_all_for_train(self, train_id: str) -> None:
        for bid in list(self.train_blocks.get(train_id, ())):
            self.release_block(train_id, bid)
        for cg in [k for k, v in self.conflict_owner.items() if v == train_id]:
            del self.conflict_owner[cg]
        self.train_block_cgs.pop(train_id, None)
        self.train_blocks.pop(train_id, None)

    def current_owner_of_resource(self, block_id: str) -> Optional[str]:
        b = self.graph.blocks_by_id.get(block_id)
        if b is None:
            return None
        res_id = b.get("resource_id") or block_id
        return self.resource_owner.get(res_id)
