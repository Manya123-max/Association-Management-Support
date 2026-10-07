import pytest
from app.services.topological_data_planner import topological_data_planner
from app.services.relational_graph_builder import relational_graph_builder
from app.services.relational_validator import relational_validator
from app.services.relational_verifier import relational_verifier

def test_map_sheet_to_sobject_exact_matching():
    sheets = [
        "Cycle__c",
        "Cycle_Channel__c",
        "Cycle_Product__c",
        "Cycle_Plan__c",
        "Cycle_Plan_Target__c",
        "Cycle_Plan_Channel__c",
        "Cycle_Plan_Product__c"
    ]
    mapped = [topological_data_planner.map_sheet_to_sobject(s) for s in sheets]
    assert mapped == sheets, f"Expected exact API name mapping, got {mapped}"
    assert len(set(mapped)) == 7, "Each sheet name must map to a unique SObject API name"

def test_unmappable_sheet_name_raises_value_error():
    with pytest.raises(ValueError, match="Unable to map sheet"):
        topological_data_planner.map_sheet_to_sobject("UnknownUnmappedSheetXYZ")

def test_cycle_detection_raises_value_error(monkeypatch):
    # Build a cyclic dependency: A -> B -> A
    cycle_objects = ["Object_A__c", "Object_B__c"]
    def mock_get_parents(obj, target_objects=None):
        if obj == "Object_A__c":
            return {"b_rel": {"parent_object": "Object_B__c"}}
        return {"a_rel": {"parent_object": "Object_A__c"}}

    from app.services.salesforce_metadata_service import salesforce_metadata_service
    monkeypatch.setattr(salesforce_metadata_service, "get_parents", mock_get_parents)

    with pytest.raises(ValueError, match="Cycle or unresolved dependencies detected"):
        relational_graph_builder.compute_load_order(cycle_objects)

def test_rule_a_cross_cycle_plan_channel_blocked():
    sheet_data = {
        "Cycle_Channel__c": {
            "records": [{"External_Id__c": "CHAN-01", "Cycle__r.External_Id__c": "CYC-01"}]
        },
        "Cycle_Plan__c": {
            "records": [{"External_Id__c": "PLAN-01", "Cycle__r.External_Id__c": "CYC-02"}]  # Different cycle
        },
        "Cycle_Plan_Channel__c": {
            "records": [{"External_Id__c": "CPC-01", "Cycle_Plan__r.External_Id__c": "PLAN-01", "Cycle_Channel__r.External_Id__c": "CHAN-01"}]
        }
    }
    load_order = ["Cycle_Channel__c", "Cycle_Plan__c", "Cycle_Plan_Channel__c"]
    graph = {
        "Cycle_Channel__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}},
        "Cycle_Plan__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}},
        "Cycle_Plan_Channel__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}}
    }
    val = relational_validator.validate_workbook(sheet_data, load_order, graph)
    assert not val["valid"]
    assert any("Rule A Violation" in err for err in val["errors"])

def test_rule_b_cross_channel_plan_product_blocked():
    sheet_data = {
        "Cycle_Product__c": {
            "records": [{"External_Id__c": "PROD-01", "Cycle_Channel__r.External_Id__c": "CHAN-01"}]
        },
        "Cycle_Plan_Channel__c": {
            "records": [{"External_Id__c": "CPC-01", "Cycle_Channel__r.External_Id__c": "CHAN-02"}]  # Different channel
        },
        "Cycle_Plan_Product__c": {
            "records": [{"External_Id__c": "CPP-01", "Cycle_Plan_Channel__r.External_Id__c": "CPC-01", "Cycle_Product__r.External_Id__c": "PROD-01"}]
        }
    }
    load_order = ["Cycle_Product__c", "Cycle_Plan_Channel__c", "Cycle_Plan_Product__c"]
    graph = {
        "Cycle_Product__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}},
        "Cycle_Plan_Channel__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}},
        "Cycle_Plan_Product__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}}
    }
    val = relational_validator.validate_workbook(sheet_data, load_order, graph)
    assert not val["valid"]
    assert any("Rule B Violation" in err for err in val["errors"])

def test_duplicate_external_id_blocked():
    sheet_data = {
        "Cycle__c": {
            "records": [
                {"External_Id__c": "CYC-01", "Name": "Cycle 1"},
                {"External_Id__c": "CYC-01", "Name": "Cycle 1 Duplicate"}
            ]
        }
    }
    load_order = ["Cycle__c"]
    graph = {"Cycle__c": {"external_id": "External_Id__c", "writable": {}, "picklists": {}, "parents": {}}}
    val = relational_validator.validate_workbook(sheet_data, load_order, graph)
    assert not val["valid"]
    assert any("Duplicate External ID" in err for err in val["errors"])

def test_verifier_readback_count_mismatch_fails_closed():
    exec_results = {
        "layer_results": {
            "Cycle__c": {"inserted_count": 4, "created_ids": ["a01", "a02", "a03", "a04"], "failed_count": 0},
            "Cycle_Channel__c": {"inserted_count": 12, "created_ids": ["b01", "b02"], "failed_count": 10}  # Mismatch!
        }
    }
    plan = {
        "object_plans": {
            "Cycle__c": {"total_rows": 4},
            "Cycle_Channel__c": {"total_rows": 12}
        }
    }
    res = relational_verifier.verify_load(exec_results, plan)
    assert not res["verified"], "Verifier must fail closed when live count does not match expected count"
