"""Trazabilidad: auditoría de acciones y versionado de prácticas."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from .models import Auditoria, Practica, PracticaVersion

CAMPOS_PRACTICA = [
    "id", "tipo", "periodo", "estado", "archivo_id", "lote_id", "cuit", "profesional_nombre",
    "lugar_atencion", "domicilio", "rrn", "afiliado_numero", "afiliado_denominacion", "fecha_prestacion",
    "codigo_original", "cod_practica", "cuenta", "descripcion", "tipo_importe", "cantidad", "honorario", "gasto", "total", "total_fact",
    "anticipo", "saldo", "coseguro", "observaciones", "version", "updated_at", "updated_by",
]


def jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def practica_dict(p: Practica, con_origen: bool = False) -> dict:
    d = {c: jsonable(getattr(p, c)) for c in CAMPOS_PRACTICA}
    if con_origen:
        d["datos_origen"] = p.datos_origen
    return d


def auditar(db: Session, usuario: str | None, accion: str, entidad: str | None = None,
            entidad_id: Any = None, detalle: dict | None = None, ip: str | None = None) -> None:
    db.add(Auditoria(usuario=usuario, accion=accion, entidad=entidad,
                     entidad_id=None if entidad_id is None else str(entidad_id)[:60],
                     detalle={k: jsonable(v) for k, v in (detalle or {}).items()}, ip=ip))


def versionar(db: Session, p: Practica, accion: str, usuario: str | None, nueva: bool = False) -> None:
    """Guarda la foto de la práctica DESPUÉS del cambio con número de versión creciente."""
    if not nueva:
        p.version = (p.version or 1) + 1
    p.updated_by = usuario
    p.updated_at = datetime.utcnow()
    db.flush()
    db.add(PracticaVersion(practica_id=p.id, version=p.version, accion=accion,
                           datos=practica_dict(p), usuario=usuario))
