from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base, TimestampMixin

if TYPE_CHECKING:
    from . import Mention, Project


class Brand(TimestampMixin, Base):
    """
    Настройки бренда: ключевые слова для матчинга, стоп-слова,
    risk-слова для повышения приоритета,
    positive-слова для явного добавления позитивности.
    """

    __tablename__ = "brands"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)

    project: Mapped["Project"] = relationship(back_populates="brands")
    mentions: Mapped[list["Mention"]] = relationship(
        back_populates="brand",
        cascade="all, delete-orphan",
    )
    keywords: Mapped[list["BrandKeyword"]] = relationship(
        back_populates="brand",
        cascade="all, delete-orphan",
    )
    exclusions: Mapped[list["BrandExclusion"]] = relationship(
        back_populates="brand",
        cascade="all, delete-orphan",
    )
    risk_keywords: Mapped[list["BrandRiskKeyword"]] = relationship(
        back_populates="brand",
        cascade="all, delete-orphan",
    )
    positive_keywords: Mapped[list["BrandPositiveKeyword"]] = relationship(
        back_populates="brand",
        cascade="all, delete-orphan",
    )

    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_brand_project_name"),)


class BrandKeyword(Base):
    """Ключевые слова / фразы для поиска упоминаний бренда."""

    __tablename__ = "brand_keywords"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    value: Mapped[str] = mapped_column(Text, nullable=False)

    brand: Mapped["Brand"] = relationship(back_populates="keywords")

    __table_args__ = (
        Index("ix_brand_keyword_brand_id", "brand_id"),
        UniqueConstraint("brand_id", "value", name="uq_brand_keyword"),
    )


class BrandExclusion(Base):
    """Стоп-слова: упоминания с ними игнорируются."""

    __tablename__ = "brand_exclusions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    value: Mapped[str] = mapped_column(Text, nullable=False)

    brand: Mapped["Brand"] = relationship(back_populates="exclusions")

    __table_args__ = (
        Index("ix_brand_exclusion_brand_id", "brand_id"),
        UniqueConstraint("brand_id", "value", name="uq_brand_exclusion"),
    )


class BrandRiskKeyword(Base):
    """Слова-триггеры повышенного риска."""

    __tablename__ = "brand_risk_keywords"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    value: Mapped[str] = mapped_column(Text, nullable=False)

    brand: Mapped["Brand"] = relationship(back_populates="risk_keywords")

    __table_args__ = (
        Index("ix_brand_risk_keyword_brand_id", "brand_id"),
        UniqueConstraint("brand_id", "value", name="uq_brand_risk_keyword"),
    )


class BrandPositiveKeyword(Base):
    """Слова-триггеры явного позитивного контекста.

    Упоминания, содержащие хотя бы одно из таких слов, помечаются
    как положительные — аналог risk-слов, но в обратную сторону.
    """

    __tablename__ = "brand_positive_keywords"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    value: Mapped[str] = mapped_column(Text, nullable=False)

    brand: Mapped["Brand"] = relationship(back_populates="positive_keywords")

    __table_args__ = (
        Index("ix_brand_positive_keyword_brand_id", "brand_id"),
        UniqueConstraint("brand_id", "value", name="uq_brand_positive_keyword"),
    )
