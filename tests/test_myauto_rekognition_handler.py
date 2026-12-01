"""Lecture 8 (optional): the Lambda of serverless/project_4_myauto_rekognition (no AWS needed)."""

import importlib.util
import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.conftest import make_client_error

PROJECT_DIR = Path(__file__).resolve().parents[1] / "serverless" / "project_4_myauto_rekognition"
HANDLER_FILE = PROJECT_DIR / "handler.py"
BUCKET = "myauto-images-123456789012-dev"

LABELS = {
    "Labels": [
        {
            "Name": "Car", "Confidence": 99.51,
            "Instances": [{"BoundingBox": {"Width": 0.9}}],
            "Parents": [{"Name": "Vehicle"}, {"Name": "Transportation"}],
            "Categories": [{"Name": "Vehicles and Automotive"}],
        },
        {"Name": "Wheel", "Confidence": 97.0, "Instances": [], "Parents": [], "Categories": []},
    ],
    "LabelModelVersion": "3.0",
    "ResponseMetadata": {"HTTPStatusCode": 200},
}

TEXT = {
    "TextDetections": [
        {"DetectedText": "AA-123-BB", "Type": "LINE", "Id": 0, "Confidence": 98.25},
        {"DetectedText": "AA-123-BB", "Type": "WORD", "Id": 1, "ParentId": 0, "Confidence": 98.25},
    ],
    "TextModelVersion": "3.0",
}


@pytest.fixture
def handler(monkeypatch):
    """The Lambda module, loaded from its file, with fake Rekognition and DynamoDB clients."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("DYNAMO_DB_TABLE", "rekognitionAnalysesDB")
    spec = importlib.util.spec_from_file_location("myauto_rekognition_handler", HANDLER_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.rekognition = MagicMock()
    module.rekognition.detect_labels.return_value = json.loads(json.dumps(LABELS))
    module.rekognition.detect_text.return_value = json.loads(json.dumps(TEXT))
    module.dynamodb = MagicMock()
    return module


def s3_event(*keys, bucket=BUCKET):
    return {
        "Records": [
            {"s3": {"bucket": {"name": bucket}, "object": {"key": key, "size": 1000}}}
            for key in keys
        ]
    }


def saved_items(handler):
    table = handler.dynamodb.Table.return_value
    return [call.kwargs["Item"] for call in table.put_item.call_args_list]


def test_sample_event_is_a_valid_s3_event(handler):
    event = json.loads((PROJECT_DIR / "events" / "s3_put_car_image.json").read_text())
    assert handler.start_processing_media(event, None) == {"analysed": 1, "skipped": 0}


@pytest.mark.parametrize(
    "key, expected",
    [("myauto/123/123_1.jpg", "123"), ("123_4.JPG", "123"), ("cars/red car.png", None)],
)
def test_car_id_from_key(handler, key, expected):
    assert handler.car_id_from_key(key) == expected


def test_image_is_sent_to_both_rekognition_apis(handler):
    handler.start_processing_media(s3_event("myauto/123/123_1.jpg"), None)

    image = {"S3Object": {"Bucket": BUCKET, "Name": "myauto/123/123_1.jpg"}}
    handler.rekognition.detect_labels.assert_called_once_with(
        Image=image, MaxLabels=handler.MAX_LABELS, MinConfidence=handler.MIN_CONFIDENCE
    )
    handler.rekognition.detect_text.assert_called_once_with(Image=image)
    handler.dynamodb.Table.assert_called_with("rekognitionAnalysesDB")


def test_saved_item_shape(handler):
    handler.start_processing_media(s3_event("myauto/123/123_1.jpg"), None)

    [item] = saved_items(handler)
    assert item["imageKey"] == f"{BUCKET}/myauto/123/123_1.jpg"
    assert item["carId"] == "123"
    assert item["sizeBytes"] == 1000
    assert item["labelNames"] == ["Car", "Wheel"]
    assert item["labels"][0] == {
        "Name": "Car",
        "Confidence": Decimal("99.51"),
        "Parents": ["Vehicle", "Transportation"],
        "Categories": ["Vehicles and Automotive"],
    }
    # only whole lines, the WORD copy is dropped
    assert item["detectedText"] == [{"Text": "AA-123-BB", "Confidence": Decimal("98.25")}]
    assert item["labelModelVersion"] == "3.0"
    assert "ResponseMetadata" not in item
    assert not any(isinstance(v, float) for v in item.values())


def test_url_encoded_key_is_decoded(handler):
    handler.start_processing_media(s3_event("myauto/my+car%281%29.jpg"), None)
    assert saved_items(handler)[0]["key"] == "myauto/my car(1).jpg"


def test_non_images_are_skipped(handler):
    result = handler.start_processing_media(s3_event("myauto/notes.txt", "myauto/README"), None)
    assert result == {"analysed": 0, "skipped": 2}
    handler.rekognition.detect_labels.assert_not_called()


def test_unreadable_image_is_saved_as_an_error(handler):
    handler.rekognition.detect_labels.side_effect = make_client_error("InvalidImageFormatException")

    result = handler.start_processing_media(s3_event("myauto/123/broken.jpg"), None)

    assert result == {"analysed": 1, "skipped": 0}
    [item] = saved_items(handler)
    assert item["error"] == "InvalidImageFormatException"
    assert "labels" not in item


def test_failure_is_raised_after_the_other_images(handler):
    def detect_labels(Image, **kwargs):
        if Image["S3Object"]["Name"].endswith("bad.jpg"):
            raise make_client_error("ThrottlingException")
        return json.loads(json.dumps(LABELS))

    handler.rekognition.detect_labels.side_effect = detect_labels

    with pytest.raises(RuntimeError, match="bad.jpg"):
        handler.start_processing_media(s3_event("myauto/1/bad.jpg", "myauto/2/good.jpg"), None)

    assert [item["key"] for item in saved_items(handler)] == ["myauto/2/good.jpg"]


def test_serverless_yml_uses_the_assignment_table_name():
    text = (PROJECT_DIR / "serverless.yml").read_text()
    assert "tableName: rekognitionAnalysesDB" in text
    assert "handler: handler.start_processing_media" in text
    for suffix in (".jpg", ".jpeg", ".png"):
        assert f"suffix: {suffix}" in text
