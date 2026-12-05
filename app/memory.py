"""Case memory in Cognee (M4, stretch). Held and gated cases' people and companies go in;
a new case that shares one of them with an earlier case fires linked_prior_case.

Cognee only retrieves. Whether a retrieved note really names the entity is checked in code,
so the gate's fact does not rest on a model's reading. CASE_MEMORY=off turns it all off.

python -m app.memory reset     wipe the memory (stop the worker first)
"""
import asyncio
import os
import re
import threading

from app import config, screening

DATASET = "sanctions_cases"
LOOKUP_TIMEOUT_S = 20
_NOTE = re.compile(r"Sanctions case (C-\d+)\..*?Entities: \[(.*?)\]", re.S)

_loop = None
_cognee = None
_setup = threading.Lock()
_write = None  # asyncio.Lock, so two cases are never cognified at once


def enabled() -> bool:
    return config.CASE_MEMORY == "on"


def _start():
    """Import Cognee once, on Gemini, with one event loop that every call shares."""
    global _loop, _cognee, _write
    with _setup:
        if _cognee is None:
            # All of these must be set before the import, or Cognee defaults to OpenAI.
            os.environ.update({
                "LLM_PROVIDER": "gemini", "LLM_MODEL": "gemini/gemini-4-hydrogen",
                "LLM_API_KEY": config.GEMINI_API_KEY,
                "EMBEDDING_PROVIDER": "gemini", "EMBEDDING_MODEL": "gemini/gemini-embedding-001",
                "EMBEDDING_API_KEY": config.GEMINI_API_KEY, "EMBEDDING_DIMENSIONS": "3072",
                "CACHING": "false", "TELEMETRY_DISABLED": "1",
            })
            os.environ.setdefault("LOG_LEVEL", "ERROR")
            import cognee

            cognee.config.system_root_directory(str(config.ROOT / ".cognee" / "system"))
            cognee.config.data_root_directory(str(config.ROOT / ".cognee" / "data"))
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True).start()
            _write = asyncio.Lock()
            _cognee = cognee
    return _cognee


def _submit(coro):
    return asyncio.run_coroutine_threadsafe(coro, _loop)


def note_for(case_id: str, gate: dict, recipient: dict, entities: list[str]) -> str:
    owners = [e for e in entities if e != recipient["name"]]
    text = (f"Sanctions case {case_id}. Decision: {gate['tier']}, rule {gate['rule']}. "
            f"Entities: [{'; '.join(entities)}] "
            f"Recipient {recipient.get('kind', 'party')} {recipient['name']} ({recipient.get('country') or 'country unknown'})")
    return text + (f" is owned by {', '.join(owners)}." if owners else ".")


async def _remember(text: str) -> None:
    async with _write:
        await _cognee.add([text], dataset_name=DATASET)
        await _cognee.cognify([DATASET])


def remember(case_id: str, gate: dict, recipient: dict, entities: list[str], done=None) -> None:
    """Store a held or gated case. Runs in the background and never blocks a payment.
    `done(error)` is called when it finishes, with None on success."""
    if not enabled() or gate["tier"] == "clear":
        return
    _start()

    def finished(future):
        error = future.exception()
        print(f"[memory] {case_id} " + (f"not stored: {type(error).__name__}" if error else "stored"), flush=True)
        if done:
            done(error)

    _submit(_remember(note_for(case_id, gate, recipient, entities))).add_done_callback(finished)


async def _notes(name: str) -> list[str]:
    from cognee import SearchType

    try:
        results = await _cognee.search(query_text=name, query_type=SearchType.CHUNKS, datasets=[DATASET], top_k=5)
    except Exception as exc:
        # An empty memory is not a failure. Cognee reports it as NoDataError, DatasetNotFoundError,
        # or a CogneeValidationError whose message starts with SearchPreconditionError.
        if any(name in f"{type(exc).__name__}: {exc}"
               for name in ("NoDataError", "DatasetNotFoundError", "SearchPreconditionError")):
            return []
        raise
    return [item.get("text", "") for r in results for item in (r.get("search_result") or [])]


async def _linked(entities: list[str], exclude_case_id: str) -> list[dict]:
    found = await asyncio.gather(*(_notes(e) for e in entities))
    links = []
    for entity, notes in zip(entities, found):
        wanted = screening.normalize(entity)
        for text in notes:
            m = _NOTE.search(text)
            # Vector search always returns its nearest notes, so check the name is really there.
            if m and m.group(1) != exclude_case_id and wanted in {screening.normalize(n) for n in m.group(2).split(";")}:
                link = {"entity": entity, "case_id": m.group(1)}
                if link not in links:
                    links.append(link)
    return links


def linked(entities: list[str], exclude_case_id: str) -> list[dict]:
    """Earlier held or gated cases that share an entity with this one. Raises on failure
    or timeout, and the pipeline then holds the payment."""
    if not enabled():
        return []
    _start()
    return _submit(_linked(entities, exclude_case_id)).result(timeout=LOOKUP_TIMEOUT_S)


async def _reset() -> None:
    await _cognee.prune.prune_data()
    await _cognee.prune.prune_system(metadata=True)


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["reset"]:
        _start()
        _submit(_reset()).result(timeout=120)
        print("case memory wiped")
