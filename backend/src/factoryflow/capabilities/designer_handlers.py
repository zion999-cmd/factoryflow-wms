"""Warehouse Designer capability handlers (P0006.2).

Kept in their own module because the Designer is a **product surface** on top of the existing
services, not another business capability of the WMS core. `contracts.make_handlers` merges
these into its dispatch table, and the Designer contracts are counted separately from the 75
standard business capabilities.

Everything here delegates to `designer_service`; the handler layer only deals with the wire
format (base64 payloads, action dispatch) and with audit attribution.
"""

from __future__ import annotations

import base64
import io
from typing import Any, Callable

from sqlalchemy.orm import Session

from factoryflow.audit.security import audit_business
from factoryflow.errors import ValidationError
from factoryflow.services import designer_service


def build_handlers(session: Session, *, scope, actor: Callable[[], str],
                   ) -> dict[str, Callable[[dict], dict]]:
    """Designer handlers bound to one session and one verified data scope."""

    def _plan(payload: dict):
        kind = payload["kind"]
        if kind == "rack_grid":
            return designer_service.plan_rack_grid(session, scope=scope, payload=payload)
        if kind == "floor_area":
            return designer_service.plan_floor_area(session, scope=scope, payload=payload)
        if kind == "bulk_edit":
            return designer_service.plan_bulk_edit(session, scope=scope, payload=payload)
        if kind == "duplicate_area":
            return designer_service.plan_duplicate_area(session, scope=scope, payload=payload)
        raise ValidationError(f"unknown design kind {kind!r}")

    def structure(payload: dict) -> dict:
        return designer_service.structure(
            session, scope=scope, warehouse_id=payload["warehouse_id"],
            zone_id=payload.get("zone_id"), aisle_id=payload.get("aisle_id"),
            rack_id=payload.get("rack_id"), level_no=payload.get("level_no"),
            search=payload.get("search"),
            offset=int(payload.get("offset", 0)), limit=int(payload.get("limit", 500)))

    def preview(payload: dict) -> dict:
        plan = _plan(payload)
        body = plan.as_dict()
        if plan.counts.get("locations", 0) > 500:
            # Bounded response: a 2400-location plan is described by counts plus a sample, and
            # the canvas draws from the structure tree rather than from this list.
            for key in ("locations", "racks", "aisles"):
                block = body["objects"].get(key)
                if block:
                    body["objects"][key] = block[:200]
                    body["objects"][f"{key}_truncated"] = len(block) > 200
        return body

    def apply(payload: dict) -> dict:
        kind = payload["kind"]
        if kind == "excel":
            rows = payload.get("rows")
            numbers = payload.get("row_numbers")
            if rows is None and payload.get("content_base64"):
                rows, numbers = _xlsx_rows(base64.b64decode(payload["content_base64"]))
            plan = designer_service.plan_excel_import(
                session, scope=scope, warehouse_id=payload["warehouse_id"],
                rows=rows or [], row_numbers=numbers)
            # `apply_excel_plan` requires the confirmation digest, locks the warehouse, re-reads
            # the facts and re-plans; both HTTP entry points go through it.
            result = designer_service.apply_excel_plan(
                session, scope=scope, plan=plan,
                expected_digest=payload.get("batch_digest"))
            audit_business(session, action="designer.excel_applied", entity="warehouse",
                           entity_id=str(payload["warehouse_id"]), actor=actor(),
                           metadata={"created": result["created"],
                                     "updated": result["updated"]})
            return {"kind": kind, "created": result, "counts": plan.counts}
        plan = _plan(payload)
        # Bound to the preview the operator confirmed; a missing or stale digest is refused.
        result = designer_service.apply_plan(
            session, scope=scope, plan=plan, actor=actor(),
            expected_digest=payload.get("plan_digest"))
        if payload.get("draft_id"):
            # Throws (and so rolls the whole application back) when the draft is not this design.
            designer_service.mark_draft_applied(
                session, draft_id=int(payload["draft_id"]),
                command_ref=str(payload.get("command_ref") or ""),
                scope=scope, warehouse_id=plan.warehouse_id, plan=plan)
        audit_business(session, action="designer.applied", entity="warehouse",
                       entity_id=str(payload["warehouse_id"]), actor=actor(),
                       metadata={"kind": kind, "locations": result["locations"],
                                 "stacks": result["stacks"]})
        return {"kind": kind, "created": result, "counts": plan.counts}

    def drafts(payload: dict) -> dict:
        """Read-only: listing and reading design working material (CAP-DSN-004)."""
        action = payload["action"]
        if action == "list":
            return {"action": action, "drafts": designer_service.list_drafts(
                session, scope=scope, warehouse_id=payload["warehouse_id"],
                kind=payload.get("kind"))}
        if action == "get":
            return {"action": action, "draft": designer_service.get_draft(
                session, scope=scope, draft_id=payload["draft_id"])}
        return {"action": action, "backgrounds": designer_service.list_backgrounds(
            session, scope=scope, warehouse_id=payload["warehouse_id"])}

    def design_write(payload: dict) -> dict:
        """Design working material and withdrawal (CAP-DSN-009, designer.write)."""
        action = payload["action"]
        if action == "save":
            row = designer_service.save_draft(
                session, scope=scope, warehouse_id=payload["warehouse_id"],
                kind=payload.get("kind", "rack_grid"), name=payload.get("name", ""),
                payload=payload.get("payload") or {}, actor=actor())
            audit_business(session, action="designer.draft_saved", entity="design_draft",
                           entity_id=str(row.id), actor=actor(), metadata={"kind": row.kind})
            return {"action": action, "id": row.id, "status": row.status}
        if action == "discard":
            return {"action": action, "draft": designer_service.discard_draft(
                session, scope=scope, draft_id=payload["draft_id"])}
        if action == "save_background":
            row = designer_service.save_background(
                session, scope=scope, warehouse_id=payload["warehouse_id"],
                name=payload.get("name", ""), parsed=payload.get("payload") or {},
                actor=actor())
            return {"action": action, "id": row.id}
        result = designer_service.withdraw(
            session, scope=scope, warehouse_id=payload["warehouse_id"],
            codes=list(payload.get("codes") or []),
            mode=payload.get("mode", "retire"), reason=payload.get("reason", ""),
            actor=actor())
        audit_business(session, action="designer.withdrawn", entity="warehouse",
                       entity_id=str(payload["warehouse_id"]), actor=actor(),
                       metadata={"codes": len(payload.get("codes") or []),
                                 "mode": result["mode"], "withdrawn": result["withdrawn"]})
        return {"action": action, **result}

    def _assert_archive_is_small_enough(data: bytes) -> None:
        """Bound the *expanded* size as well: a small zip can inflate to gigabytes."""
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                total = sum(info.file_size for info in archive.infolist())
        except zipfile.BadZipFile:
            raise ValidationError("the file is not a readable .xlsx workbook") from None
        if total > designer_service.EXCEL_MAX_UNCOMPRESSED_BYTES:
            raise ValidationError(
                "the workbook expands to more than "
                f"{designer_service.EXCEL_MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MiB")

    def _xlsx_rows(data: bytes) -> tuple[list[dict[str, Any]], list[int]]:
        """Read a workbook into rows plus the *real* worksheet row each row came from."""
        from openpyxl import load_workbook

        if len(data) > designer_service.EXCEL_MAX_BYTES:
            raise ValidationError(
                f"the workbook is larger than "
                f"{designer_service.EXCEL_MAX_BYTES // (1024 * 1024)} MiB")
        _assert_archive_is_small_enough(data)
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.active
        values = []
        for row_number, raw in enumerate(sheet.iter_rows(values_only=True), start=1):
            values.append((row_number, raw))
            if row_number > designer_service.EXCEL_MAX_ROWS + 1:
                raise ValidationError(
                    f"the sheet has more than {designer_service.EXCEL_MAX_ROWS} data rows")
        if not values:
            return [], []
        headers = [str(cell).strip() if cell is not None else "" for cell in values[0][1]]
        rows: list[dict[str, Any]] = []
        numbers: list[int] = []
        for row_number, raw in values[1:]:
            if raw is None or all(cell is None or str(cell).strip() == "" for cell in raw):
                continue
            rows.append({headers[index]: value
                         for index, value in enumerate(raw) if index < len(headers)})
            numbers.append(row_number)
        return rows, numbers

    def excel(payload: dict) -> dict:
        action = payload["action"]
        if action == "template":
            data = designer_service.excel_template()
            return {"action": action, "filename": "warehouse-designer-template.xlsx",
                    "content_base64": base64.b64encode(data).decode("ascii")}
        if action == "export":
            data = designer_service.excel_export(
                session, scope=scope, warehouse_id=payload["warehouse_id"],
                zone_id=payload.get("zone_id"))
            audit_business(session, action="designer.excel_exported", entity="warehouse",
                           entity_id=str(payload["warehouse_id"]), actor=actor(),
                           metadata={"bytes": len(data)})
            return {"action": action, "filename": f"warehouse-{payload['warehouse_id']}.xlsx",
                    "content_base64": base64.b64encode(data).decode("ascii")}
        rows = payload.get("rows")
        numbers = payload.get("row_numbers")
        if rows is None and payload.get("content_base64"):
            rows, numbers = _xlsx_rows(base64.b64decode(payload["content_base64"]))
        plan = designer_service.plan_excel_import(
            session, scope=scope, warehouse_id=payload["warehouse_id"], rows=rows or [],
            row_numbers=numbers)
        if action == "import_preview":
            # The full batch digest binds a later apply to *this* file, so a truncated preview
            # sample can never be the thing that gets written.
            return {"action": action, "counts": plan.counts, "conflicts": plan.conflicts,
                    "applicable": plan.applicable,
                    "batch": plan.objects.get("batch", {}),
                    "creates": plan.objects.get("creates", [])[:200],
                    "updates": plan.objects.get("updates", [])[:200]}
        result = designer_service.apply_excel_plan(
            session, scope=scope, plan=plan,
            expected_digest=payload.get("batch_digest"))
        audit_business(session, action="designer.excel_applied", entity="warehouse",
                       entity_id=str(payload["warehouse_id"]), actor=actor(),
                       metadata={"created": result["created"], "updated": result["updated"]})
        return {"action": action, "created": result, "counts": plan.counts}

    def dxf(payload: dict) -> dict:
        """Read-only parse (CAP-DSN-006). Persisting the underlay is CAP-DSN-009."""
        designer_service.assert_warehouse_scope(scope, payload["warehouse_id"])
        return designer_service.parse_dxf(
            base64.b64decode(payload["content_base64"]),
            name=payload.get("name", "underlay"),
            unit_override=payload.get("unit_override"), scale=payload.get("scale"))

    def occupancy(payload: dict) -> dict:
        return designer_service.occupancy(
            session, scope=scope, warehouse_id=payload["warehouse_id"],
            zone_id=payload.get("zone_id"), owner_id=payload.get("owner_id"),
            offset=int(payload.get("offset", 0)), limit=int(payload.get("limit", 1000)))

    def labels(payload: dict) -> dict:
        codes = payload.get("codes")
        return designer_service.labels(
            session, scope=scope, warehouse_id=payload["warehouse_id"],
            codes=list(codes) if codes is not None else None,
            copies=int(payload.get("copies", 1)),
            zone_id=payload.get("zone_id"), rack_id=payload.get("rack_id"))

    return {
        "CAP-DSN-001": structure,
        "CAP-DSN-002": preview,
        "CAP-DSN-003": apply,
        "CAP-DSN-004": drafts,
        "CAP-DSN-009": design_write,
        "CAP-DSN-005": excel,
        "CAP-DSN-006": dxf,
        "CAP-DSN-007": occupancy,
        "CAP-DSN-008": labels,
    }
