import pytest
from pydantic import ValidationError
from teamhub_shared import sample_events
from teamhub_shared.events import EventBridgeBus
from teamhub_shared.models import BuildData, HubEvent


def test_key_is_source_and_raw_id():
    event = sample_events.build(False, raw_id="abc")
    assert event.key == "ci:abc"
    assert isinstance(event.payload(), BuildData)
    assert event.change_id() == "CHG-1042"


def test_data_is_typed_by_event_type():
    raw = sample_events.build(True).model_dump(mode="json")
    with pytest.raises(ValidationError):
        HubEvent.model_validate(raw | {"type": "DeployFinished"})  # build data, deploy type


def test_cardholder_data_is_refused_anywhere_in_the_event():
    raw = sample_events.alert().model_dump(mode="json")
    raw["data"]["title"] = "card 4111111111111111 declined"
    with pytest.raises(ValidationError):
        HubEvent.model_validate(raw)


def test_eventbridge_bus_raises_when_an_entry_is_refused():
    class Client:
        def put_events(self, Entries):  # noqa: N803 - boto3 casing
            self.entries = Entries
            return {"FailedEntryCount": 1, "Entries": [{"ErrorCode": "x"}]}

    client = Client()
    with pytest.raises(RuntimeError):
        EventBridgeBus("teamhub", "us-east-1", client).publish(sample_events.deploy())
    assert client.entries[0]["EventBusName"] == "teamhub"
