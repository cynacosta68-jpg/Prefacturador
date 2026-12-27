"""Modelo de datos. Todo lo que antes vivía en memoria o en disco efímero ahora persiste en PostgreSQL."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Index, Integer, LargeBinary, Numeric,
                        String, Text, UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# Tipos de reporte: nunca se mezclan (problema 2)
AMBULATORIO = "AMBULATORIO"
PRACTICAS_ESP = "PRACTICAS_ESP"
TIPOS = (AMBULATORIO, PRACTICAS_ESP)
ETIQUETA_TIPO = {AMBULATORIO: "Ambulatorio", PRACTICAS_ESP: "Prácticas Esp"}

# Estados de una práctica
P_PENDIENTE = "PENDIENTE"     # Administración de prácticas
P_APROBADA = "APROBADA"       # Facturación a emitir
P_EMITIDA = "EMITIDA"         # En un lote de template (Repositorios)
P_ELIMINADA = "ELIMINADA"     # Baja lógica (restaurable)


def _now() -> datetime:
    return datetime.utcnow()


class AppUser(Base):
    __tablename__ = "app_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    rol: Mapped[str] = mapped_column(String(20), default="operador")  # admin | operador
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Estado de la última sesión de trabajo (sección, filtros, período, selección) → reanudación
    ui_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ui_state_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AppSession(Base):
    __tablename__ = "app_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    user: Mapped[AppUser] = relationship()


class Profesional(Base):
    __tablename__ = "profesionales"
    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(200), index=True)
    matricula: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cuit: Mapped[str] = mapped_column(String(11), unique=True, index=True)
    categoria: Mapped[str | None] = mapped_column(String(60), nullable=True)
    especialidad: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cuenta: Mapped[str | None] = mapped_column(String(20), nullable=True)  # → matricula del template EVWEB
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    credenciales: Mapped[list["Credencial"]] = relationship(
        back_populates="profesional", cascade="all, delete-orphan", order_by="Credencial.id")


class Credencial(Base):
    """Acceso a Conexia. Una misma credencial (p.ej. de una clínica) puede cubrir muchos CUIT."""
    __tablename__ = "credenciales"
    __table_args__ = (UniqueConstraint("profesional_id", "usuario_conexia", name="uq_cred_prof_usuario"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    profesional_id: Mapped[int] = mapped_column(ForeignKey("profesionales.id", ondelete="CASCADE"), index=True)
    usuario_conexia: Mapped[str] = mapped_column(String(120), index=True)
    clave_cifrada: Mapped[str | None] = mapped_column(Text, nullable=True)  # Fernet
    estado: Mapped[str] = mapped_column(String(20), default="ok")  # ok | sin_datos | invalida | inactiva
    ultimo_login_ok: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ultimo_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    profesional: Mapped[Profesional] = relationship(back_populates="credenciales")


class Job(Base):
    """Una corrida del bot (Ambulatorio o Prácticas Esp) para un período. Reanudable."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20), index=True)
    periodo: Mapped[str] = mapped_column(String(7), index=True)  # YYYY-MM
    # pendiente | ejecutando | pausado | cancelado | finalizado | error
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", index=True)
    creado_por: Mapped[str | None] = mapped_column(String(80), nullable=True)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    mensaje: Mapped[str | None] = mapped_column(Text, nullable=True)
    heartbeat: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    tareas: Mapped[list["JobTarea"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="JobTarea.orden")


class JobTarea(Base):
    """Una tarea = un CUIT con una credencial. Se ordenan agrupadas por credencial (problema 1)."""
    __tablename__ = "job_tareas"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    credencial_id: Mapped[int | None] = mapped_column(ForeignKey("credenciales.id", ondelete="SET NULL"), nullable=True)
    profesional_id: Mapped[int | None] = mapped_column(ForeignKey("profesionales.id", ondelete="SET NULL"), nullable=True)
    grupo: Mapped[str] = mapped_column(String(120))  # usuario de Conexia
    cuit: Mapped[str] = mapped_column(String(11))
    profesional_nombre: Mapped[str] = mapped_column(String(200))
    orden: Mapped[int] = mapped_column(Integer)
    # pendiente | ejecutando | ok | sin_datos | error | omitida
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", index=True)
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    mensaje: Mapped[str | None] = mapped_column(Text, nullable=True)
    archivos: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    job: Mapped[Job] = relationship(back_populates="tareas")


class JobLog(Base):
    __tablename__ = "job_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=_now)
    nivel: Mapped[str] = mapped_column(String(10), default="INFO")
    mensaje: Mapped[str] = mapped_column(Text)


class Archivo(Base):
    """PDF (o HTML de respaldo) descargado de Conexia o subido a mano. Se guarda en la base (bytea)."""
    __tablename__ = "archivos"
    __table_args__ = (UniqueConstraint("sha256", name="uq_archivo_sha"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    tipo: Mapped[str] = mapped_column(String(20), index=True)
    periodo: Mapped[str] = mapped_column(String(7), index=True)
    profesional_id: Mapped[int | None] = mapped_column(ForeignKey("profesionales.id", ondelete="SET NULL"), nullable=True)
    cuit: Mapped[str | None] = mapped_column(String(11), nullable=True, index=True)
    profesional_nombre: Mapped[str | None] = mapped_column(String(200), nullable=True)
    usuario_conexia: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lugar_atencion: Mapped[str | None] = mapped_column(String(300), nullable=True)
    domicilio: Mapped[str | None] = mapped_column(String(300), nullable=True)
    nombre_archivo: Mapped[str] = mapped_column(String(300))
    formato: Mapped[str] = mapped_column(String(10), default="pdf")  # pdf | html
    contenido: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64))
    tamanio: Mapped[int] = mapped_column(Integer, default=0)
    origen: Mapped[str] = mapped_column(String(10), default="bot")  # bot | manual
    analizado: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    analizado_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    filas: Mapped[int] = mapped_column(Integer, default=0)
    duplicadas: Mapped[int] = mapped_column(Integer, default=0)
    tipo_detectado: Mapped[str | None] = mapped_column(String(20), nullable=True)
    validado_total: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    advertencias: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Control de totales: lo que dice el reporte vs. lo que suma el listado
    resumen_reporte: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    control_estado: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    control_detalle: Mapped[list | None] = mapped_column(JSON, nullable=True, deferred=True)
    control_fallas: Mapped[int] = mapped_column(Integer, default=0)
    error_lectura: Mapped[str | None] = mapped_column(Text, nullable=True)
    criterio_honorario: Mapped[str | None] = mapped_column(String(10), nullable=True)  # TOTAL_FACT | SALDO
    # PDF "impreso" (sin texto): palabras leídas por OCR, para no repetir el OCR en cada revisión
    ocr_cache: Mapped[dict | None] = mapped_column(JSON, nullable=True, deferred=True)
    leido_ocr: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    control_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    vinculadas: Mapped[list | None] = mapped_column(JSON, nullable=True)  # prácticas iguales ya cargadas por otro archivo
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Practica(Base):
    __tablename__ = "practicas"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_practica_dedup"),
        Index("ix_practica_tipo_estado", "tipo", "estado"),
        Index("ix_practica_listado", "estado", "periodo", "tipo", "profesional_nombre"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20))
    periodo: Mapped[str] = mapped_column(String(7), index=True)
    estado: Mapped[str] = mapped_column(String(12), default=P_PENDIENTE)
    archivo_id: Mapped[int | None] = mapped_column(ForeignKey("archivos.id", ondelete="SET NULL"), nullable=True, index=True)
    lote_id: Mapped[int | None] = mapped_column(ForeignKey("lotes_template.id", ondelete="SET NULL"), nullable=True, index=True)
    profesional_id: Mapped[int | None] = mapped_column(ForeignKey("profesionales.id", ondelete="SET NULL"), nullable=True)
    cuit: Mapped[str | None] = mapped_column(String(11), index=True)
    profesional_nombre: Mapped[str | None] = mapped_column(String(200))
    lugar_atencion: Mapped[str | None] = mapped_column(String(300))
    domicilio: Mapped[str | None] = mapped_column(String(300))
    rrn: Mapped[str | None] = mapped_column(String(30))
    afiliado_numero: Mapped[str | None] = mapped_column(String(30))
    afiliado_denominacion: Mapped[str | None] = mapped_column(String(200))
    fecha_prestacion: Mapped[datetime | None] = mapped_column(DateTime)
    codigo_original: Mapped[str | None] = mapped_column(String(30))
    cod_practica: Mapped[str | None] = mapped_column(String(6))
    # cuenta (matrícula EVWEB) SOLO para esta práctica; vacía = la cuenta del profesional
    cuenta: Mapped[str | None] = mapped_column(String(20), nullable=True)
    descripcion: Mapped[str | None] = mapped_column(String(300))
    tipo_importe: Mapped[str | None] = mapped_column(String(4))  # Prácticas Esp.: H (honorario) / G, GE (gasto)
    cantidad: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("1"))
    honorario: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    gasto: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))  # importe considerado = honorario + gasto
    total_fact: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)  # Total Fact. del reporte (informativo)
    anticipo: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    saldo: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    coseguro: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    datos_origen: Mapped[dict | None] = mapped_column(JSON, deferred=True)  # fila cruda tal como salió del PDF
    observaciones: Mapped[str | None] = mapped_column(Text)
    dedup_key: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    updated_by: Mapped[str | None] = mapped_column(String(80))


class PracticaVersion(Base):
    """Cada cambio de una práctica guarda una foto completa (historial de versiones)."""
    __tablename__ = "practica_versiones"
    id: Mapped[int] = mapped_column(primary_key=True)
    practica_id: Mapped[int] = mapped_column(ForeignKey("practicas.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    accion: Mapped[str] = mapped_column(String(40))
    datos: Mapped[dict] = mapped_column(JSON)
    usuario: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class LoteTemplate(Base):
    __tablename__ = "lotes_template"
    id: Mapped[int] = mapped_column(primary_key=True)
    periodo: Mapped[str] = mapped_column(String(7), index=True)
    version: Mapped[int] = mapped_column(Integer)  # correlativo por período
    estado: Mapped[str] = mapped_column(String(12), default="EMITIDO")  # EMITIDO | DESHECHO
    tipos: Mapped[str | None] = mapped_column(String(60))
    filas: Mapped[int] = mapped_column(Integer, default=0)
    total_honorario: Mapped[Decimal] = mapped_column(Numeric(16, 2), default=Decimal("0"))
    total_gasto: Mapped[Decimal] = mapped_column(Numeric(16, 2), default=Decimal("0"))
    nombre_archivo: Mapped[str] = mapped_column(String(200))
    contenido: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    snapshot: Mapped[list | None] = mapped_column(JSON, deferred=True)  # filas exactas del template emitido
    creado_por: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    deshecho_por: Mapped[str | None] = mapped_column(String(80))
    deshecho_at: Mapped[datetime | None] = mapped_column(DateTime)


class Auditoria(Base):
    __tablename__ = "auditoria"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    usuario: Mapped[str | None] = mapped_column(String(80), index=True)
    accion: Mapped[str] = mapped_column(String(60), index=True)
    entidad: Mapped[str | None] = mapped_column(String(40))
    entidad_id: Mapped[str | None] = mapped_column(String(60))
    detalle: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))


class Parametro(Base):
    __tablename__ = "parametros"
    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now, server_default=func.now())
