from unittest.mock import Mock

import pytest
from django.urls import reverse

from .imports import ValidationFailure, load_contract
from .mapping_suggestions import suggest_mapping
from .tableau import inspect_workbook


def test_tableau_extracts_field_metadata_without_connection_credentials():
    result = inspect_workbook(b"""
        <workbook><datasources><datasource name="Students">
        <connection class="postgres" password="do-not-extract"/>
        <column name="[Level]" datatype="string"/>
        <column name="[Label]" datatype="string"><calculation formula="[Level]"/></column>
        </datasource></datasources><worksheets><worksheet name="Enrolments"/></worksheets></workbook>
    """)
    assert result["datasources"] == [{"name": "Students", "connections": ["postgres"]}]
    assert result["fields"][1]["calculated"]
    assert result["worksheets"] == ["Enrolments"]
    assert "do-not-extract" not in str(result)
    with pytest.raises(ValidationFailure, match="no DTD"):
        inspect_workbook(b"<!DOCTYPE workbook><workbook/>")


def test_mapping_suggestion_is_bounded_to_original_header_and_definition(settings, monkeypatch):
    settings.MAPPING_AI_MODEL = "fixture-model"
    settings.MAPPING_AI_API_KEY = "test-credential"
    completion = Mock()
    completion.json.return_value = {"output": [{
        "type": "message", "content": [{
            "type": "output_text",
            "text": '{"header":"Student count","definition_id":"enrolments-v1#value"}',
        }],
    }]}
    request = Mock(return_value=completion)
    monkeypatch.setattr("reports.mapping_suggestions.requests.post", request)
    assert suggest_mapping(load_contract(), "value", ["Student count"]) == "Student count"
    assert suggest_mapping(load_contract(), "value", ["Applications"]) is None
    assert request.call_args.kwargs["json"]["store"] is False


def test_liveness(client):
    assert client.get(reverse("live")).json() == {"status": "ok"}
