"""Ask a question and stream the answer with its sources (Server-Sent Events).

Events, in order:
  sources  the retrieved passages, before any text
  token    {"text": "..."} zero or more times (raw model output)
  done     the FINAL result; its "text" has invalid citation markers removed and must replace the
           streamed text. Also says whether the answer was refused, uncited or empty.
  error    {"message": "..."} instead of done if something failed
"""
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import current_user
from app.api.jobs import SSE_HEADERS
from app.core.accounts import User
from app.core.ollama import OllamaError
from app.rag import prompt
from app.rag.pipeline import DoneEvent, SourcesEvent, TokenEvent

router = APIRouter(prefix="/api", tags=["chat"])
log = logging.getLogger("studybot.chat")
NO_MATERIALS = "You haven't added any study materials yet. Upload a file or add a YouTube link first."


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    collections: list[str] | None = None  # names; omit to search all of your collections


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def source_json(number: int, hit) -> dict:
    chunk = hit.chunk
    return {"n": number, "title": chunk.doc_title, "type": chunk.source_type, "location": prompt.location(hit),
            "url": prompt.source_url(hit), "header": chunk.header, "snippet": chunk.text[:400]}


def done_json(answer) -> dict:
    return {"text": answer.text, "cited": answer.cited, "invalid_citations": answer.invalid_citations,
            "refused": answer.refused, "gated": answer.gated, "empty": answer.empty,
            "seconds": round(answer.total_seconds, 1), "first_token_seconds": round(answer.first_token_seconds, 1)}


@router.post("/chat")
async def chat(body: ChatIn, request: Request, user: User = Depends(current_user)) -> StreamingResponse:
    state = request.app.state
    try:  # validate names now, so an unknown one is a clean 404 instead of a broken stream
        state.store.collection_ids(body.collections, user.id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"No collection named {exc}.") from exc
    has_materials = bool(state.store.list_documents(user_id=user.id))

    async def stream():
        if not has_materials:
            yield _sse("sources", [])
            yield _sse("done", {"text": NO_MATERIALS, "cited": [], "invalid_citations": 0, "refused": True,
                                "gated": True, "empty": False, "seconds": 0, "first_token_seconds": 0})
            return
        try:
            async for event in state.bot.ask_stream(body.question, body.collections, user_id=user.id):
                if isinstance(event, SourcesEvent):
                    yield _sse("sources", [source_json(i, h) for i, h in enumerate(event.hits, start=1)])
                elif isinstance(event, TokenEvent):
                    yield _sse("token", {"text": event.text})
                elif isinstance(event, DoneEvent):
                    yield _sse("done", done_json(event.answer))
        except OllamaError as exc:
            yield _sse("error", {"message": str(exc)})
        except Exception:
            log.exception("chat failed")
            yield _sse("error", {"message": "Something went wrong answering that. Please try again."})

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)
