# routes/inventory.py
import os
import shutil
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from database import Batch, InspectionLog, Inventory, get_db

router = APIRouter()
templates = Jinja2Templates(directory="templates")

# Path configuration
UPLOAD_BASE = "static/inventory_photos"


# --- UTILITY ---


def calculate_price_logic(pp, te, ps):
    """Core math for the selling price"""
    pp = pp or 0.0
    te = te or 0.0
    ps = str(ps or "0").strip()

    calc_profit = 0
    try:
        if ps.endswith("%"):
            percentage = float(ps.replace("%", "")) / 100
            calc_profit = pp * percentage
        else:
            calc_profit = float(ps)
    except Exception:
        calc_profit = 0
    return round(pp + te + calc_profit, 2)


def _clean_opt(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    cleaned = val.strip()
    return cleaned or None


def _parse_opt_int(val: Optional[str]) -> Optional[int]:
    cleaned = _clean_opt(val)
    if cleaned is None:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _parse_opt_float(val: Optional[str]) -> Optional[float]:
    cleaned = _clean_opt(val)
    if cleaned is None:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _safe_next_url(next_url: Optional[str], fallback: str) -> str:
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return fallback


_STATUS_ORDER = {"Ready": 1, "In-Stock": 2, "Servicing": 3, "Sold": 4}
_VALID_SORTS = {"status_asc", "status_desc", "status_az", "status_za", "profit_desc", "profit_asc"}


def _parse_sort_tokens(sort: Optional[str]) -> List[str]:
    tokens = []
    for raw in (sort or "").split(","):
        tok = raw.strip()
        if tok in _VALID_SORTS and tok not in tokens:
            tokens.append(tok)
    return tokens


def _toggle_sort(tokens: List[str], prefix: str, default_val: str, alt_val: str) -> str:
    updated = list(tokens)
    for idx, tok in enumerate(updated):
        if tok.startswith(prefix):
            updated[idx] = alt_val if tok == default_val else default_val
            return ",".join(updated)
    updated.append(default_val)
    return ",".join(updated)


def _clear_sort(tokens: List[str], prefix: str) -> str:
    return ",".join(tok for tok in tokens if not tok.startswith(prefix))


def _build_sort_ui(sort: Optional[str]) -> dict:
    tokens = _parse_sort_tokens(sort)
    status_tok = next((t for t in tokens if t.startswith("status_")), "")
    profit_tok = next((t for t in tokens if t.startswith("profit_")), "")
    return {
        "status_tok": status_tok,
        "profit_tok": profit_tok,
        "status_priority": tokens.index(status_tok) + 1 if status_tok else 0,
        "profit_priority": tokens.index(profit_tok) + 1 if profit_tok else 0,
        "toggle_status": _toggle_sort(tokens, "status_", "status_asc", "status_desc"),
        "toggle_profit": _toggle_sort(tokens, "profit_", "profit_desc", "profit_asc"),
        "clear_status": _clear_sort(tokens, "status_"),
        "clear_profit": _clear_sort(tokens, "profit_"),
    }


def _apply_sort(query, sort: Optional[str]):
    """Applies single or multi-column inventory sorting, keeping newest ID first as tie-breaker."""
    order_clauses = []
    profit_expr = func.coalesce(Inventory.selling_price, 0.0) - func.coalesce(Inventory.purchase_price, 0.0)
    for tok in _parse_sort_tokens(sort):
        if tok == "status_asc":
            order_clauses.append(case(_STATUS_ORDER, value=Inventory.status, else_=99).asc())
        elif tok == "status_desc":
            order_clauses.append(case(_STATUS_ORDER, value=Inventory.status, else_=0).desc())
        elif tok == "status_az":
            order_clauses.append(Inventory.status.asc())
        elif tok == "status_za":
            order_clauses.append(Inventory.status.desc())
        elif tok == "profit_desc":
            order_clauses.append(profit_expr.desc())
        elif tok == "profit_asc":
            order_clauses.append(profit_expr.asc())
    order_clauses.append(Inventory.inventory_id.desc())
    return query.order_by(*order_clauses)


# --- BATCH ROUTES ---


@router.get("/batch", response_class=HTMLResponse)
async def batch_view(
    request: Request,
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    batches = db.query(Batch).order_by(Batch.id.desc()).all()
    current_date = datetime.now().strftime("%Y-%m-%d")
    return templates.TemplateResponse(
        "batch.html",
        {
            "request": request,
            "batches": batches,
            "current_date": current_date,
            "error": error,
        },
    )


@router.post("/create-batch")
async def create_batch(
    supplier: str = Form(...),
    desc: str = Form(...),
    date_str: str = Form(...),
    db: Session = Depends(get_db),
):
    date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()
    new_batch = Batch(description=desc.strip(), supplier_name=supplier.strip(), date=date_obj)
    db.add(new_batch)
    db.commit()
    return RedirectResponse(url="/batch", status_code=303)


@router.post("/update-batch")
async def update_batch(
    batch_id: int = Form(...),
    supplier: str = Form(...),
    desc: str = Form(...),
    date_str: str = Form(...),
    db: Session = Depends(get_db),
):
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if batch:
        batch.supplier_name = supplier.strip()
        batch.description = desc.strip()
        batch.date = datetime.strptime(date_str, "%Y-%m-%d").date()
        db.commit()
    return RedirectResponse(url="/batch", status_code=303)


@router.post("/delete-batch/{batch_id}")
async def delete_batch(batch_id: int, db: Session = Depends(get_db)):
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if not batch:
        return RedirectResponse(url="/batch", status_code=303)
    if db.query(Inventory).filter(Inventory.batch_id == batch_id).count() > 0:
        return RedirectResponse(url="/batch?error=Cannot+delete+a+batch+that+still+has+items", status_code=303)
    db.delete(batch)
    db.commit()
    return RedirectResponse(url="/batch", status_code=303)


# --- INVENTORY LIST & FAST ADD ---


@router.get("/add-items/{batch_pk}", response_class=HTMLResponse)
async def add_items_view(
    batch_pk: int,
    request: Request,
    sort: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    batch = db.query(Batch).filter(Batch.id == batch_pk).first()
    if not batch:
        return RedirectResponse(url="/batch", status_code=303)
    items = _apply_sort(db.query(Inventory).filter(Inventory.batch_id == batch_pk), sort).all()
    return templates.TemplateResponse(
        "add_items.html",
        {
            "request": request,
            "batch": batch,
            "items": items,
            "sort": sort or "",
            "sort_ui": _build_sort_ui(sort),
            "error": error,
        },
    )


@router.post("/save-inventory")
async def save_inventory(
    batch_pk: int = Form(...),
    brand: str = Form(...),
    model: str = Form(...),
    serial: str = Form(...),
    purchase_price: float = Form(0.0),
    profit: str = Form("0"),
    selling_price: Optional[str] = Form(None),
    status: str = Form("In-Stock"),
    lot_item_id: Optional[str] = Form(None),
    specs: Optional[str] = Form(None),
    custody: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    next_url: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    redirect_target = _safe_next_url(next_url, f"/add-items/{batch_pk}")
    serial_clean = serial.strip()
    if db.query(Inventory).filter(Inventory.serial == serial_clean).first():
        sep = "&" if "?" in redirect_target else "?"
        return RedirectResponse(url=f"{redirect_target}{sep}error=Serial+{serial_clean}+already+exists", status_code=303)

    parsed_sp = _parse_opt_float(selling_price)
    final_sp = parsed_sp if parsed_sp is not None else calculate_price_logic(purchase_price, 0.0, profit)

    new_item = Inventory(
        batch_id=batch_pk,
        lot_item_id=_parse_opt_int(lot_item_id),
        brand=brand.strip(),
        model=model.strip(),
        serial=serial_clean,
        specs=_clean_opt(specs),
        custody=_clean_opt(custody),
        notes=_clean_opt(notes),
        description_for_ecommerce=_clean_opt(description),
        purchase_price=purchase_price,
        intended_profit=profit.strip() or "0",
        selling_price=final_sp,
        status=status.strip() or "In-Stock",
    )
    db.add(new_item)
    db.commit()
    return RedirectResponse(url=redirect_target, status_code=303)


# --- INVENTORY EDIT, DELETE & PHOTO MANAGEMENT ---


@router.get("/edit-inventory/{inventory_id}", response_class=HTMLResponse)
@router.get("/edit-item/{inventory_id}", response_class=HTMLResponse)
async def edit_inventory_view(
    inventory_id: int,
    request: Request,
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    item = db.query(Inventory).filter(Inventory.inventory_id == inventory_id).first()
    if not item:
        return RedirectResponse(url="/all-items", status_code=303)

    # Filesystem check for photos
    item_dir = os.path.join(UPLOAD_BASE, str(inventory_id))
    photos = []
    if os.path.exists(item_dir):
        # Sort files numerically: 1.jpg, 2.jpg...
        photos = sorted(
            os.listdir(item_dir),
            key=lambda x: int(os.path.splitext(x)[0]) if x.split(".")[0].isdigit() else x,
        )

    suggested_price = (
        item.selling_price
        if item.selling_price is not None
        else calculate_price_logic(item.purchase_price, item.total_expenses, item.intended_profit)
    )
    batches = db.query(Batch).order_by(Batch.id.desc()).all()

    return templates.TemplateResponse(
        "edit_item.html",
        {
            "request": request,
            "item": item,
            "batches": batches,
            "suggested_price": suggested_price,
            "photos": photos,
            "current_date": datetime.now().strftime("%d-%b-%Y"),
            "error": error,
        },
    )


@router.post("/update-item")
async def update_item(
    inventory_id: int = Form(...),
    batch_id: Optional[int] = Form(None),
    lot_item_id: Optional[str] = Form(None),
    brand: str = Form(...),
    model: str = Form(...),
    serial: str = Form(...),
    specs: Optional[str] = Form(None),
    custody: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    purchase_price: float = Form(...),
    total_expenses: float = Form(...),
    profit: str = Form(...),
    selling_price: float = Form(...),
    status: str = Form(...),
    description: Optional[str] = Form(None),
    photos: List[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    item = db.query(Inventory).filter(Inventory.inventory_id == inventory_id).first()
    if not item:
        return RedirectResponse(url="/all-items", status_code=303)

    serial_clean = serial.strip()
    dup = (
        db.query(Inventory)
        .filter(Inventory.serial == serial_clean, Inventory.inventory_id != inventory_id)
        .first()
    )
    if dup:
        return RedirectResponse(
            url=f"/edit-item/{inventory_id}?error=Serial+{serial_clean}+already+assigned+to+%23{dup.inventory_id}",
            status_code=303,
        )

    # Update Database Fields
    if batch_id is not None:
        item.batch_id = batch_id
    item.lot_item_id = _parse_opt_int(lot_item_id)
    item.brand = brand.strip()
    item.model = model.strip()
    item.serial = serial_clean
    item.specs = _clean_opt(specs)
    item.custody = _clean_opt(custody)
    item.notes = _clean_opt(notes)
    item.purchase_price = purchase_price
    item.total_expenses = total_expenses
    item.intended_profit = profit.strip()
    item.selling_price = selling_price
    item.status = status
    item.description_for_ecommerce = _clean_opt(description)

    # Handle Multi-Photo Upload to Filesystem
    if photos:
        item_dir = os.path.join(UPLOAD_BASE, str(inventory_id))
        os.makedirs(item_dir, exist_ok=True)

        for photo in photos:
            if photo.filename:
                # Count current files to determine the next number
                current_files = os.listdir(item_dir)
                next_num = len(current_files) + 1

                ext = os.path.splitext(photo.filename)[1]
                file_path = os.path.join(item_dir, f"{next_num}{ext}")

                with open(file_path, "wb") as buffer:
                    shutil.copyfileobj(photo.file, buffer)

    db.commit()
    return RedirectResponse(url=f"/edit-item/{inventory_id}", status_code=303)


@router.post("/delete-item/{inventory_id}")
async def delete_item(
    inventory_id: int,
    next_url: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Deletes an unsold inventory item, its inspection logs, and its uploaded photos."""
    item = db.query(Inventory).filter(Inventory.inventory_id == inventory_id).first()
    if not item:
        return RedirectResponse(url=_safe_next_url(next_url, "/all-items"), status_code=303)

    fallback = f"/add-items/{item.batch_id}" if item.batch_id else "/all-items"
    redirect_target = _safe_next_url(next_url, fallback)

    if item.sale_id is not None or item.status == "Sold":
        return RedirectResponse(
            url=f"/edit-item/{inventory_id}?error=Cannot+delete+a+Sold+item+linked+to+sales+records",
            status_code=303,
        )

    item_dir = os.path.join(UPLOAD_BASE, str(inventory_id))
    if os.path.isdir(item_dir):
        shutil.rmtree(item_dir, ignore_errors=True)

    db.delete(item)
    db.commit()
    return RedirectResponse(url=redirect_target, status_code=303)


@router.post("/add-inspection-log/{inventory_id}")
async def add_inspection_log(
    inventory_id: int,
    log_date: str = Form(...),
    test_area: str = Form(...),
    comments: str = Form(...),
    db: Session = Depends(get_db),
):
    item = db.query(Inventory).filter(Inventory.inventory_id == inventory_id).first()
    if item and test_area.strip() and comments.strip():
        log = InspectionLog(
            inventory_id=inventory_id,
            log_date=log_date.strip(),
            test_area=test_area.strip(),
            comments=comments.strip(),
        )
        db.add(log)
        db.commit()
    return RedirectResponse(url=f"/edit-item/{inventory_id}", status_code=303)


@router.post("/delete-inspection-log/{log_id}")
async def delete_inspection_log(log_id: int, db: Session = Depends(get_db)):
    log = db.query(InspectionLog).filter(InspectionLog.id == log_id).first()
    if not log:
        return RedirectResponse(url="/all-items", status_code=303)
    inventory_id = log.inventory_id
    db.delete(log)
    db.commit()
    return RedirectResponse(url=f"/edit-item/{inventory_id}", status_code=303)


@router.post("/delete-photo/{inventory_id}/{filename}")
async def delete_photo(inventory_id: int, filename: str):
    """Deletes a specific photo from the item's folder"""
    file_path = os.path.join(UPLOAD_BASE, str(inventory_id), filename)
    if os.path.exists(file_path):
        os.remove(file_path)

    return RedirectResponse(url=f"/edit-item/{inventory_id}", status_code=303)


@router.get("/all-items", response_class=HTMLResponse)
async def all_items_view(
    request: Request,
    status: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    sort: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    all_rows = db.query(Inventory).order_by(Inventory.inventory_id.desc()).all()
    status_counts = {
        "All": len(all_rows),
        "Ready": sum(1 for i in all_rows if i.status == "Ready"),
        "Servicing": sum(1 for i in all_rows if i.status == "Servicing"),
        "In-Stock": sum(1 for i in all_rows if i.status == "In-Stock"),
        "Sold": sum(1 for i in all_rows if i.status == "Sold"),
    }

    query = db.query(Inventory)
    if status and status != "All":
        query = query.filter(Inventory.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Inventory.brand.ilike(pattern),
                Inventory.model.ilike(pattern),
                Inventory.serial.ilike(pattern),
                Inventory.specs.ilike(pattern),
                Inventory.custody.ilike(pattern),
                Inventory.notes.ilike(pattern),
            )
        )

    items = _apply_sort(query, sort).all()
    batches = db.query(Batch).order_by(Batch.id.desc()).all()

    return templates.TemplateResponse(
        "all_items.html",
        {
            "request": request,
            "items": items,
            "batches": batches,
            "status_counts": status_counts,
            "selected_status": status or "All",
            "q": q or "",
            "sort": sort or "",
            "sort_ui": _build_sort_ui(sort),
            "error": error,
        },
    )
