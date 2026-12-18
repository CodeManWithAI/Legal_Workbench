from fastapi import Request

from . import intake_tasks as tasks
from .intake_access import dispatch
from .protocol import PREFIX

C = PREFIX + "/cases/{case_id}"
B = C + "/submissions/{batch_id}"
I = B + "/items/{item_id}"


def register(app, execute):
    def call(*args, **kwargs):
        return dispatch(execute, *args, **kwargs)

    @app.get(C + "/intake-options")
    def options(request: Request, case_id: str):
        return call(request, tasks.options, authorize=tasks.visible)

    @app.get(C + "/intake-tasks")
    def get_tasks(request: Request, case_id: str):
        return call(request, tasks.tasks, authorize=tasks.visible)

    @app.post(C + "/intake-tasks")
    def create_task(request: Request, case_id: str, body: dict):
        return call(request, tasks.create_task, body, tasks.manager, 201)

    from . import batches

    @app.post(C + "/submissions")
    def create_batch(request: Request, case_id: str, body: dict):
        return call(request, batches.create_batch, body, batches.upload, 201)

    from . import transfer

    @app.post(I + "/upload-sessions")
    def issue(
        request: Request, case_id: str, batch_id: str, item_id: str, body: dict | None = None
    ):
        return call(request, transfer.upload_session, body, transfer.writable, 201)

    @app.put(I + "/upload-sessions/{sid}/parts/{n}")
    async def part(request: Request, case_id: str, batch_id: str, item_id: str, sid: str, n: int):
        from starlette.concurrency import run_in_threadpool

        from .intake_access import LIMITS

        request.state.chunk = None
        length = request.headers.get("content-length", "")
        if (
            request.headers.get("content-type") == "application/octet-stream"
            and length.isdecimal()
            and len(length) < 12
            and 0 < int(length) <= LIMITS["part_size"]
        ):
            buf = bytearray()
            async for piece in request.stream():
                if len(buf) + len(piece) > int(length):
                    break
                buf.extend(piece)
            else:
                if len(buf) == int(length):
                    request.state.chunk = bytes(buf)
        return await run_in_threadpool(call, request, transfer.save_part, {}, transfer.writable)

    @app.post(I + "/merge")
    def merge(request: Request, case_id: str, batch_id: str, item_id: str, body: dict):
        return call(request, transfer.merge, body, transfer.owner)

    @app.post(B + "/submit")
    def submit(request: Request, case_id: str, batch_id: str, body: dict | None = None):
        return call(request, batches.submit, body, transfer.owner, 202)

    from fastapi import Query

    @app.get(B)
    def detail(request: Request, case_id: str, batch_id: str):
        return call(request, batches.detail, authorize=tasks.visible)

    @app.get(C + "/submissions")
    def listing(
        request: Request,
        case_id: str,
        task_id: str = "",
        state: str = "",
        cursor: str = Query("", max_length=4096),
        limit: int = Query(20, ge=1, le=100),
    ):
        return call(
            request,
            batches.batches,
            {"task_id": task_id, "state": state, "cursor": cursor, "limit": limit},
            tasks.visible,
        )

    from . import originals

    @app.get(I + "/original")
    def original(request: Request, case_id: str, batch_id: str, item_id: str, file_version_id: str):
        return call(request, originals.original, {"file_version_id": file_version_id})

    @app.post(I + "/source-check")
    def source_check(request: Request, case_id: str, batch_id: str, item_id: str, body: dict):
        return call(request, originals.source_check, body, originals.reviewable)

    @app.patch(I + "/organization")
    def organization(request: Request, case_id: str, batch_id: str, item_id: str, body: dict):
        return call(request, originals.organization, body, originals.can_organize)

    @app.post(I + "/report-misfile")
    def misfile(request: Request, case_id: str, batch_id: str, item_id: str, body: dict):
        return call(request, originals.report_misfile, body, originals.reporter)
