"""The ``kb_index`` job: make one document's passages (the knowledge base plan; delta's ``kb_index``
handler).

Message: ``{"document_id": str, "force": bool}``. The job calls ``get_chunks``, which makes the
passages when they are not current (running OCR first when the document has none) and records the
outcome in ``kb_docs``. A deleted document ends the job quietly; a failure is recorded on the
document's index (``failed``, with the error) and the message goes to the dead-letter queue.
"""

import logging

import analytiq_data as ad

logger = logging.getLogger(__name__)


async def process_kb_index_msg(analytiq_client, msg, force: bool = False):
    msg_id = str(msg["_id"])
    body = msg.get("msg") or {}
    document_id = body.get("document_id")
    if not document_id:
        logger.error(f"KB index message {msg_id} has no document_id")
        await ad.queue.delete_msg(analytiq_client, ad.kb.KB_INDEX_QUEUE, msg_id)
        return
    doc = await ad.common.doc.get_doc(analytiq_client, document_id)
    if not doc or not doc.get("team_id"):
        logger.info(f"KB index: document {document_id} is gone")
        await ad.queue.delete_msg(analytiq_client, ad.kb.KB_INDEX_QUEUE, msg_id)
        return
    try:
        await ad.kb.get_chunks(analytiq_client, doc["team_id"], document_id, force=bool(body.get("force") or force))
    except ad.kb.KbDocumentGone:
        logger.info(f"KB index: document {document_id} was deleted during its indexing")
    except Exception as e:
        logger.error(f"KB index of {document_id} failed: {e}")
        try:
            await ad.queue.move_to_dlq(analytiq_client, ad.kb.KB_INDEX_QUEUE, msg_id, str(e))
        except Exception:
            pass
        return
    await ad.queue.delete_msg(analytiq_client, ad.kb.KB_INDEX_QUEUE, msg_id)
