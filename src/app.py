"""
HTTP API для нотаток (варіант 2, Лаб. 5): POST/GET/DELETE + key phrases via Comprehend.
Новий ендпоінт: GET /notes/{id}/phrases — витяг ключових фраз через detect_key_phrases().
"""

import json
import os
import uuid
from datetime import datetime, timezone

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
LOG_BUCKET = os.environ["LOG_BUCKET"]

# boto3-клієнти ініціалізуються поза handler (фаза INIT) —
# при warm start вони перевикористовуються між викликами.
dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")
comprehend = boto3.client("comprehend", region_name="eu-central-1")
table = dynamodb.Table(TABLE_NAME)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_operation(operation: str, note_id: str | None, extra: dict | None = None) -> None:
    """Записує запис про операцію в S3 (об'єкт на кожну подію)."""
    key = f"logs/{datetime.now(timezone.utc).strftime('%Y/%m/%d')}/{uuid.uuid4()}.json"
    payload = {
        "operation": operation,
        "note_id": note_id,
        "timestamp": _utc_now_iso(),
        **(extra or {}),
    }
    s3.put_object(
        Bucket=LOG_BUCKET,
        Key=key,
        Body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json; charset=utf-8",
    )


def _response(status_code: int, body: dict | None = None, no_body: bool = False):
    out = {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
    }
    if no_body:
        out["body"] = ""
    else:
        out["body"] = json.dumps(body if body is not None else {}, ensure_ascii=False)
    return out


def handler(event, context):
    try:
        http = event.get("requestContext", {}).get("http") or {}
        method = http.get("method", "")
        raw_path = event.get("rawPath") or ""
        path_params = event.get("pathParameters") or {}

        # POST /notes — створення нотатки
        if method == "POST" and raw_path.rstrip("/") == "/notes":
            body_raw = event.get("body") or "{}"
            body = json.loads(body_raw) if isinstance(body_raw, str) else body_raw
            text = body.get("text", "")
            note_id = str(uuid.uuid4())
            created_at = _utc_now_iso()
            item = {"id": note_id, "text": text, "created_at": created_at}
            table.put_item(Item=item)
            log_operation("POST", note_id, {"created_at": created_at})
            return _response(201, {"id": note_id, "created_at": created_at})

        # GET /notes/{id}/phrases — витяг ключових фраз через Comprehend
        if method == "GET" and raw_path.endswith("/phrases"):
            note_id = path_params.get("id")
            if not note_id:
                # Витягуємо id з шляху вручну: /notes/<id>/phrases
                parts = raw_path.strip("/").split("/")
                note_id = parts[1] if len(parts) >= 3 else None

            if not note_id:
                return _response(400, {"message": "Missing note id"})

            resp = table.get_item(Key={"id": note_id})
            if "Item" not in resp:
                log_operation("GET_PHRASES", note_id, {"result": "not_found"})
                return _response(404, {"message": "Not found"})

            it = resp["Item"]
            text = it.get("text", "")

            if not text:
                return _response(400, {"message": "Note has no text to analyze"})

            # Обмеження Comprehend: 5 000 байт UTF-8
            text_truncated = text.encode("utf-8")[:4900].decode("utf-8", errors="ignore")

            try:
                comprehend_result = comprehend.detect_key_phrases(
                    Text=text_truncated,
                    LanguageCode="en",
                )
                key_phrases = [
                    {"text": p["Text"], "score": round(p["Score"], 4)}
                    for p in comprehend_result.get("KeyPhrases", [])
                ]
            except Exception as comp_err:
                print(f"Comprehend error: {comp_err!s}")
                return _response(502, {"message": f"AI service error: {comp_err!s}"})

            # Зберігаємо ключові фрази як окремий атрибут у DynamoDB
            phrase_strings = [p["text"] for p in key_phrases]
            table.update_item(
                Key={"id": note_id},
                UpdateExpression="SET key_phrases = :kp, phrases_updated_at = :ts",
                ExpressionAttributeValues={
                    ":kp": phrase_strings,
                    ":ts": _utc_now_iso(),
                },
            )

            log_operation("GET_PHRASES", note_id, {"phrases_count": len(key_phrases)})
            return _response(200, {
                "id": note_id,
                "key_phrases": key_phrases,
                "phrases_count": len(key_phrases),
            })

        note_id = path_params.get("id")
        if not note_id and raw_path.startswith("/notes/"):
            note_id = raw_path.split("/notes/", 1)[-1].strip("/") or None

        # GET /notes/{id} — отримання нотатки
        if method == "GET" and note_id:
            resp = table.get_item(Key={"id": note_id})
            if "Item" not in resp:
                log_operation("GET", note_id, {"result": "not_found"})
                return _response(404, {"message": "Not found"})
            it = resp["Item"]
            log_operation("GET", note_id, {"result": "ok"})
            return _response(200, {
                "id": it["id"],
                "text": it.get("text", ""),
                "created_at": it["created_at"],
                "key_phrases": it.get("key_phrases", []),
            })

        # DELETE /notes/{id} — видалення нотатки
        if method == "DELETE" and note_id:
            existing = table.get_item(Key={"id": note_id})
            if "Item" not in existing:
                log_operation("DELETE", note_id, {"result": "not_found"})
                return _response(404, {"message": "Not found"})
            table.delete_item(Key={"id": note_id})
            log_operation("DELETE", note_id, {"result": "deleted"})
            return {"statusCode": 204, "headers": {}, "body": ""}

        return _response(405, {"message": "Method Not Allowed"})
    except Exception as e:
        print(f"Error: {e!s}")
        return _response(500, {"message": "Internal Server Error"})
