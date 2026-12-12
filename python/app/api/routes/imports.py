"""Administrator-only ingestion endpoints, using the existing auth and session."""

from datetime import date
from pathlib import Path as FilePath
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.api.dependencies import DatabaseSession, require_role
from app.core.config import PYTHON_ROOT, get_settings
from app.models import Role
from app.schemas.imports import ConfirmRequest, ImportType, MappingRequest
from app.services import imports
from app.services.auth import AuthContext
from app.services.import_files import ImportInvalid


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["Data imports"], dependencies=[Depends(private_response)])
AdminContext = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
ImportID = Annotated[int, Path(gt=0)]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]
ImportStatus = Literal["UPLOADED", "VALIDATING", "READY", "IMPORTING", "COMPLETED", "FAILED", "CANCELLED"]


@router.get("/imports/limits")
def upload_limits(context: AdminContext):
    return imports.limits()


@router.get("/imports/summary")
def import_summary(session: DatabaseSession, context: AdminContext):
    return imports.summary(session, context)


@router.get("/imports/mapping-templates")
def column_templates(session: DatabaseSession, context: AdminContext, page: Page = 1, page_size: PageSize = 20, import_type: ImportType | None = None):
    return imports.mapping_templates(session, context, page=page, page_size=page_size, import_type=import_type)


@router.get("/imports/templates/{import_type}", response_class=Response)
def csv_template(import_type: ImportType, context: AdminContext):
    # This is a closed allowlist, unrelated to user-uploaded filenames/paths.
    path: FilePath = PYTHON_ROOT.parent / "data" / "sample" / "imports" / f"{import_type}.csv"
    return Response(content=path.read_bytes(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="smartstock-demo-{import_type}.csv"', "Cache-Control": "no-store", "X-Sample-Data": "demonstration-only"})


@router.post("/imports/upload", status_code=201, openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {"type": "object", "required": ["file", "import_type"], "properties": {"file": {"type": "string", "format": "binary"}, "import_type": {"type": "string", "enum": ["products", "suppliers", "sales"]}, "source_system": {"type": "string", "default": "store_export"}}}}}}})
async def upload_file(request: Request, session: DatabaseSession, context: AdminContext):
    # The ASGI middleware bounds the complete body before multipart parsing.
    # Context manager closes all SpooledTemporaryFiles, including failures.
    async with request.form(max_files=1, max_fields=3, max_part_size=1024 * 1024) as form:
        if set(form) - {"file", "import_type", "source_system"} or any(len(form.getlist(key)) != 1 for key in form):
            raise ImportInvalid("Provide one file, one import_type and an optional source_system; no other form fields are accepted.")
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise ImportInvalid("Select a CSV or XLSX file.")
        import_type, source = form.get("import_type"), form.get("source_system", "store_export")
        if not isinstance(import_type, str) or not isinstance(source, str):
            raise ImportInvalid("Import type and source system must be text.")
        content = bytearray()
        while chunk := await upload.read(64 * 1024):
            content.extend(chunk)
            if len(content) > get_settings().import_max_bytes:
                raise HTTPException(status_code=413, detail="The file exceeds the configured byte limit.")
        return await run_in_threadpool(imports.upload, session, context, filename=upload.filename, content=bytes(content), import_type=import_type, source_system=source)


@router.get("/imports")
def import_history(session: DatabaseSession, context: AdminContext, page: Page = 1, page_size: PageSize = 20, import_type: ImportType | None = None, status: ImportStatus | None = None):
    return imports.history(session, context, page=page, page_size=page_size, import_type=import_type, status=status)


@router.get("/imports/{import_id}")
@router.get("/imports/{import_id}/status")
def import_detail(import_id: ImportID, session: DatabaseSession, context: AdminContext):
    return imports.get_import(session, context, import_id)


@router.post("/imports/{import_id}/mapping")
def set_mapping(import_id: ImportID, payload: MappingRequest, session: DatabaseSession, context: AdminContext):
    return imports.map_columns(session, context, import_id, payload)


@router.get("/imports/{import_id}/preview")
def import_preview(import_id: ImportID, session: DatabaseSession, context: AdminContext, page: Page = 1, page_size: PageSize = 20, filter: Literal["all", "valid", "invalid", "duplicates", "unresolved", "rejected"] = "all"):
    return imports.preview(session, context, import_id, page=page, page_size=page_size, filter=filter)


@router.get("/imports/{import_id}/errors")
def row_errors(import_id: ImportID, session: DatabaseSession, context: AdminContext, page: Page = 1, page_size: PageSize = 20):
    return imports.errors(session, context, import_id, page=page, page_size=page_size)


@router.post("/imports/{import_id}/confirm")
def confirm_import(import_id: ImportID, payload: ConfirmRequest, session: DatabaseSession, context: AdminContext):
    return imports.confirm(session, context, import_id, payload.revision)


@router.post("/imports/{import_id}/cancel")
def cancel_import(import_id: ImportID, session: DatabaseSession, context: AdminContext):
    return imports.cancel(session, context, import_id)


@router.get("/historical-sales/summary", tags=["Historical sales"])
def historical_summary(session: DatabaseSession, context: AdminContext, from_date: date | None = None, to_date: date | None = None, product_id: Annotated[int | None, Query(gt=0)] = None):
    return imports.sales_summary(session, context, from_date=from_date, to_date=to_date, product_id=product_id)
