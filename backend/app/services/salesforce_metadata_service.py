import logging
from typing import Dict, Any, List, Optional, Tuple
from app.core.tenant_context import current_tenant_id
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("salesforce_metadata_service")
logger.setLevel(logging.INFO)

class SalesforceMetadataService:
    """
    Metadata Service for introspecting Salesforce SObject schemas at runtime.
    Caches describe results per execution run.
    """

    def __init__(self):
        self._cache: Dict[Tuple[str, str], Dict[str, Any]] = {}  # (tenant, object) -> describe

    def clear_cache(self):
        """Clears the metadata cache for a new run."""
        self._cache.clear()

    def get_describe(self, object_name: str, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetches and caches full describe metadata for a target SObject."""
        norm_name = object_name.strip()
        cache_key = (current_tenant_id(), norm_name)
        if not force_refresh and cache_key in self._cache:
            return self._cache[cache_key]

        try:
            salesforce_service.connect()
            if salesforce_service.sf:
                desc = salesforce_service.sf.restful(f"sobjects/{norm_name}/describe")
            else:
                desc = salesforce_service.get_object_schema(norm_name)
        except Exception as e:
            logger.warning(f"Salesforce describe fallback for {norm_name}: {e}")
            desc = {"fields": [{"name": "External_Id__c", "createable": True, "type": "string"}]}

        self._cache[cache_key] = desc
        return desc

    def get_fields(self, object_name: str) -> List[Dict[str, Any]]:
        """Returns all fields for an SObject."""
        desc = self.get_describe(object_name)
        return desc.get("fields", [])

    def get_writable_fields(self, object_name: str) -> Dict[str, str]:
        """Returns map of createable field API name -> field data type."""
        fields = self.get_fields(object_name)
        writable = {}
        for f in fields:
            if f.get("createable", False) or f.get("name") in ["Id", "External_Id__c"]:
                writable[f["name"]] = f.get("type", "string")
        return writable

    def get_picklists(self, object_name: str) -> Dict[str, List[str]]:
        """Returns map of picklist field API name -> list of active picklist values."""
        fields = self.get_fields(object_name)
        picklists = {}
        for f in fields:
            if f.get("type") == "picklist":
                vals = [p.get("value") for p in f.get("picklistValues", []) if p.get("active", True)]
                picklists[f["name"]] = vals
        return picklists

    def get_external_id_field(self, object_name: str) -> Optional[str]:
        """Finds external ID field on an object if registered in Salesforce with externalId == True."""
        fields = self.get_fields(object_name)
        for f in fields:
            if f.get("externalId", False):
                return f["name"]
        return None

    def get_parents(self, object_name: str, target_objects: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
        """
        Returns map of relationship field API name -> parent object details.
        """
        fields = self.get_fields(object_name)
        parents = {}
        target_set = set(target_objects) if target_objects else None

        for f in fields:
            if f.get("type") == "reference" and f.get("referenceTo"):
                ref_obj = f["referenceTo"][0]
                if target_set is None or ref_obj in target_set:
                    rel_name = f.get("relationshipName")
                    if not rel_name:
                        rel_name = f["name"][:-3] + "__r" if f["name"].endswith("__c") else f["name"] + "Rel"
                    parents[f["name"]] = {
                        "parent_object": ref_obj,
                        "relationship_name": rel_name,
                        "nillable": f.get("nillable", True),
                        "cascade_delete": f.get("cascadeDelete", False)
                    }
        return parents


salesforce_metadata_service = SalesforceMetadataService()
