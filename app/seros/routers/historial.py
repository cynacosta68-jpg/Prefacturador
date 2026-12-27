from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import cast, func, or_, select, String
from sqlalchemy.orm import Session

from ..audit import jsonable
from ..db import get_db
from ..models import AppUser, Auditoria
from ..security import current_user

router = APIRouter(prefix="/api", tags=["historial"])


@router.get("/historial")
def historial(usuario: str = "", accion: str = "", desde: str = "", hasta: str = "", q: str = "",
              pagina: int = 1, por_pagina: int = 100, db: Session = Depends(get_db), _: AppUser = Depends(current_user)):
    stmt = select(Auditoria)
    if usuario:
        stmt = stmt.where(Auditoria.usuario == usuario)
    if accion:
        stmt = stmt.where(Auditoria.accion.like(f"{accion}%"))
    try:
        if desde:
            stmt = stmt.where(Auditoria.ts >= datetime.fromisoformat(desde))
        if hasta:
            stmt = stmt.where(Auditoria.ts < datetime.fromisoformat(hasta) + timedelta(days=1))
    except ValueError:
        raise HTTPException(422, "Fecha inválida (AAAA-MM-DD)")
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Auditoria.entidad_id.ilike(like), cast(Auditoria.detalle, String).ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    por_pagina = max(1, min(total, 20000)) if por_pagina <= 0 else max(20, min(por_pagina, 1000))
    filas = db.scalars(stmt.order_by(Auditoria.id.desc()).offset((max(1, pagina) - 1) * por_pagina)
                       .limit(por_pagina)).all()
    return {
        "total": total, "pagina": pagina, "paginas": max(1, -(-total // por_pagina)), "por_pagina": por_pagina,
        "usuarios": sorted(u for u in db.scalars(select(Auditoria.usuario).distinct()) if u),
        "acciones": sorted({a.split(".")[0] for a in db.scalars(select(Auditoria.accion).distinct())}),
        "filas": [{"id": a.id, "ts": jsonable(a.ts), "usuario": a.usuario, "accion": a.accion,
                   "entidad": a.entidad, "entidad_id": a.entidad_id, "detalle": a.detalle, "ip": a.ip}
                  for a in filas],
    }
