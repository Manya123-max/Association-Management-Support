import logging
from typing import Dict, Any, List, Set
from collections import defaultdict, deque
from app.services.salesforce_metadata_service import salesforce_metadata_service

logger = logging.getLogger("relational_graph_builder")
logger.setLevel(logging.INFO)

class RelationalGraphBuilder:
    """
    Builds an SObject relationship dependency graph from Salesforce describe metadata
    and computes topological load order (parents before children).
    """

    def build_graph(self, objects: List[str]) -> Dict[str, Any]:
        """
        Builds graph dictionary mapping object -> parent relationships and metadata.
        """
        graph = {}
        for obj in objects:
            parents = salesforce_metadata_service.get_parents(obj, target_objects=objects)
            picklists = salesforce_metadata_service.get_picklists(obj)
            writable = salesforce_metadata_service.get_writable_fields(obj)
            ext_id = salesforce_metadata_service.get_external_id_field(obj)

            master_detail = [
                f_name for f_name, p_info in parents.items()
                if p_info.get("cascade_delete", False)
            ]

            graph[obj] = {
                "external_id": ext_id,
                "parents": parents,
                "master_detail": master_detail,
                "writable": writable,
                "picklists": picklists
            }
        return graph

    def compute_load_order(self, objects: List[str]) -> List[str]:
        """
        Computes topological sort order (parent objects before child objects).
        """
        graph = self.build_graph(objects)
        in_degree = {obj: 0 for obj in objects}
        adj = defaultdict(list)

        for child_obj, details in graph.items():
            parent_objs = set()
            for rel_field, p_info in details["parents"].items():
                parent_obj = p_info["parent_object"]
                if parent_obj != child_obj:  # Avoid self-references
                    parent_objs.add(parent_obj)

            for p in parent_objs:
                adj[p].append(child_obj)
                in_degree[child_obj] += 1

        queue = deque([obj for obj in objects if in_degree[obj] == 0])
        order = []

        while queue:
            node = queue.popleft()
            order.append(node)
            for neighbor in adj[node]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(order) != len(objects):
            missing = set(objects) - set(order)
            logger.warning(f"Cycle or unresolved dependencies detected in objects: {missing}. Appending remaining.")
            for m in missing:
                order.append(m)

        return order


relational_graph_builder = RelationalGraphBuilder()
