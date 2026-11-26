from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import AdminUser, require_admin
from app.database import get_db
from app.deps import CurrentUser, get_current_user, get_optional_user
from app.models import (
    Course,
    CourseMaterialPack,
    CourseMaterialPackClaim,
    CourseMaterialPackItem,
    Material,
    MaterialProcessingStatus,
    Topic,
)

router = APIRouter(prefix="/course-packs", tags=["course packs"])


class CoursePackCourseOut(BaseModel):
    id: str
    code: str
    title: str
    level: int


class CoursePackMaterialOut(BaseModel):
    id: str
    file_name: str
    file_size: int
    topic_title: str


class CoursePackSummaryOut(BaseModel):
    id: str
    course_id: str
    course_code: str
    course_title: str
    title: str
    description: str | None
    item_count: int
    created_at: str
    claimed_at: str | None = None


class CoursePackDetailOut(CoursePackSummaryOut):
    items: list[CoursePackMaterialOut]
    claimed: bool = False


class CoursePackListOut(BaseModel):
    items: list[CoursePackSummaryOut]
    total: int


class CoursePackCreateRequest(BaseModel):
    course_id: str
    title: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    material_ids: list[str] = Field(min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 3:
            raise ValueError("title must contain at least 3 non-space characters")
        return normalized


class CoursePackClaimOut(BaseModel):
    pack_id: str
    claimed: bool
    item_count: int


def _summary(
    pack: CourseMaterialPack,
    course_code: str,
    course_title: str,
    item_count: int,
    *,
    claimed_at: datetime | None = None,
) -> CoursePackSummaryOut:
    return CoursePackSummaryOut(
        id=pack.id,
        course_id=pack.course_id,
        course_code=course_code,
        course_title=course_title,
        title=pack.title,
        description=pack.description,
        item_count=item_count,
        created_at=pack.created_at.isoformat(),
        claimed_at=claimed_at.isoformat() if claimed_at else None,
    )


async def _pack_items(
    db: AsyncSession, pack_id: str
) -> list[CoursePackMaterialOut]:
    rows = (
        await db.execute(
            select(Material, Topic.title)
            .join(CourseMaterialPackItem, CourseMaterialPackItem.material_id == Material.id)
            .join(Topic, Topic.id == Material.topic_id)
            .where(
                CourseMaterialPackItem.pack_id == pack_id,
                Material.is_shared.is_(True),
                Material.processing_status == MaterialProcessingStatus.COMPLETED,
            )
            .order_by(CourseMaterialPackItem.position)
        )
    ).all()
    return [
        CoursePackMaterialOut(
            id=material.id,
            file_name=material.file_name,
            file_size=material.file_size,
            topic_title=topic_title,
        )
        for material, topic_title in rows
    ]


async def _get_pack_detail(
    db: AsyncSession,
    pack_id: str,
    user_id: str | None,
) -> CoursePackDetailOut:
    row = (
        await db.execute(
            select(CourseMaterialPack, Course.code, Course.title)
            .join(Course, Course.id == CourseMaterialPack.course_id)
            .where(
                CourseMaterialPack.id == pack_id,
                CourseMaterialPack.is_published.is_(True),
            )
        )
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Course pack not found")

    pack, course_code, course_title = row
    items = await _pack_items(db, pack_id)
    claimed = False
    if user_id:
        claimed = bool(
            await db.scalar(
                select(CourseMaterialPackClaim.pack_id).where(
                    CourseMaterialPackClaim.user_id == user_id,
                    CourseMaterialPackClaim.pack_id == pack_id,
                )
            )
        )
    result = _summary(pack, course_code, course_title, len(items))
    return CoursePackDetailOut(
        **result.model_dump(),
        items=items,
        claimed=claimed,
    )


async def _list_packs(
    db: AsyncSession,
    *,
    course_id: str | None = None,
    user_id: str | None = None,
    limit: int = 50,
) -> list[CoursePackSummaryOut]:
    item_count = (
        select(func.count())
        .select_from(CourseMaterialPackItem)
        .join(Material, Material.id == CourseMaterialPackItem.material_id)
        .where(
            CourseMaterialPackItem.pack_id == CourseMaterialPack.id,
            Material.is_shared.is_(True),
            Material.processing_status == MaterialProcessingStatus.COMPLETED,
        )
        .scalar_subquery()
    )
    statement = (
        select(CourseMaterialPack, Course.code, Course.title, item_count)
        .join(Course, Course.id == CourseMaterialPack.course_id)
        .where(CourseMaterialPack.is_published.is_(True))
        .order_by(CourseMaterialPack.created_at.desc())
        .limit(limit)
    )
    if course_id:
        statement = statement.where(CourseMaterialPack.course_id == course_id)
    if user_id:
        statement = (
            statement.join(
                CourseMaterialPackClaim,
                CourseMaterialPackClaim.pack_id == CourseMaterialPack.id,
            )
            .where(CourseMaterialPackClaim.user_id == user_id)
            .add_columns(CourseMaterialPackClaim.claimed_at)
        )

    rows = (await db.execute(statement)).all()
    return [
        _summary(
            row[0],
            row[1],
            row[2],
            row[3],
            claimed_at=row[4] if user_id else None,
        )
        for row in rows
    ]


@router.get("/admin/courses", response_model=list[CoursePackCourseOut])
async def search_pack_courses(
    search: str = Query(default="", max_length=100),
    _admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[CoursePackCourseOut]:
    statement = select(Course).order_by(Course.code).limit(50)
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        statement = statement.where(
            or_(Course.code.ilike(pattern), Course.title.ilike(pattern))
        )
    rows = (await db.execute(statement)).scalars().all()
    return [
        CoursePackCourseOut(
            id=course.id,
            code=course.code,
            title=course.title,
            level=course.level,
        )
        for course in rows
    ]


@router.get("/admin/materials", response_model=list[CoursePackMaterialOut])
async def list_pack_candidates(
    course_id: str = Query(...),
    _admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[CoursePackMaterialOut]:
    course = await db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")

    rows = (
        await db.execute(
            select(Material, Topic.title)
            .join(Topic, Topic.id == Material.topic_id)
            .where(
                Topic.course_id == course_id,
                Material.is_shared.is_(True),
                Material.processing_status == MaterialProcessingStatus.COMPLETED,
                Material.file_name.ilike("%.pdf"),
            )
            .order_by(Material.uploaded_at, Material.file_name)
        )
    ).all()

    candidates: list[CoursePackMaterialOut] = []
    seen_hashes: set[str] = set()
    for material, topic_title in rows:
        content_key = material.content_hash or material.id
        if content_key in seen_hashes:
            continue
        seen_hashes.add(content_key)
        candidates.append(
            CoursePackMaterialOut(
                id=material.id,
                file_name=material.file_name,
                file_size=material.file_size,
                topic_title=topic_title,
            )
        )
    return candidates


@router.get("/admin", response_model=list[CoursePackSummaryOut])
async def list_admin_packs(
    _admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[CoursePackSummaryOut]:
    return await _list_packs(db, limit=100)


@router.post("", response_model=CoursePackDetailOut, status_code=201)
async def create_course_pack(
    payload: CoursePackCreateRequest,
    admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CoursePackDetailOut:
    course = await db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if len(set(payload.material_ids)) != len(payload.material_ids):
        raise HTTPException(status_code=422, detail="A material can only appear once in a pack")

    rows = (
        await db.execute(
            select(Material)
            .join(Topic, Topic.id == Material.topic_id)
            .where(
                Material.id.in_(payload.material_ids),
                Topic.course_id == payload.course_id,
                Material.is_shared.is_(True),
                Material.processing_status == MaterialProcessingStatus.COMPLETED,
                Material.file_name.ilike("%.pdf"),
            )
        )
    ).scalars().all()
    materials_by_id = {material.id: material for material in rows}
    if len(materials_by_id) != len(payload.material_ids):
        raise HTTPException(
            status_code=422,
            detail="Packs can only include completed, shared PDFs from the selected course",
        )

    content_hashes = [
        material.content_hash
        for material in materials_by_id.values()
        if material.content_hash
    ]
    if len(content_hashes) != len(set(content_hashes)):
        raise HTTPException(
            status_code=422,
            detail="A pack cannot contain duplicate copies of the same PDF",
        )

    pack = CourseMaterialPack(
        course_id=course.id,
        created_by_id=admin.id,
        title=payload.title,
        description=payload.description.strip() if payload.description else None,
        is_published=True,
    )
    db.add(pack)
    await db.flush()
    for position, material_id in enumerate(payload.material_ids):
        db.add(
            CourseMaterialPackItem(
                pack_id=pack.id,
                material_id=material_id,
                position=position,
            )
        )
    await db.flush()
    return await _get_pack_detail(db, pack.id, admin.id)


@router.delete("/admin/{pack_id}", status_code=204)
async def delete_course_pack(
    pack_id: str,
    _admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> None:
    pack = await db.get(CourseMaterialPack, pack_id)
    if not pack:
        raise HTTPException(status_code=404, detail="Course pack not found")
    await db.delete(pack)
    await db.flush()


@router.get("", response_model=CoursePackListOut)
async def list_course_packs(
    course_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> CoursePackListOut:
    items = await _list_packs(db, course_id=course_id, limit=limit)
    return CoursePackListOut(items=items, total=len(items))


@router.get("/my", response_model=CoursePackListOut)
async def list_my_course_packs(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CoursePackListOut:
    items = await _list_packs(db, user_id=user.id)
    return CoursePackListOut(items=items, total=len(items))


@router.get("/{pack_id}", response_model=CoursePackDetailOut)
async def get_course_pack(
    pack_id: str,
    user: CurrentUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> CoursePackDetailOut:
    return await _get_pack_detail(db, pack_id, user.id if user else None)


@router.post("/{pack_id}/claim", response_model=CoursePackClaimOut)
async def claim_course_pack(
    pack_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CoursePackClaimOut:
    pack = await db.execute(
        select(CourseMaterialPack.id).where(
            CourseMaterialPack.id == pack_id,
            CourseMaterialPack.is_published.is_(True),
        )
    )
    if pack.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Course pack not found")

    item_count = await db.scalar(
        select(func.count())
        .select_from(CourseMaterialPackItem)
        .join(Material, Material.id == CourseMaterialPackItem.material_id)
        .where(
            CourseMaterialPackItem.pack_id == pack_id,
            Material.is_shared.is_(True),
            Material.processing_status == MaterialProcessingStatus.COMPLETED,
        )
    )
    if not item_count:
        raise HTTPException(status_code=409, detail="This course pack has no available materials")

    result = await db.execute(
        insert(CourseMaterialPackClaim)
        .values(user_id=user.id, pack_id=pack_id)
        .on_conflict_do_nothing(
            index_elements=[
                CourseMaterialPackClaim.user_id,
                CourseMaterialPackClaim.pack_id,
            ]
        )
    )
    await db.flush()
    return CoursePackClaimOut(
        pack_id=pack_id,
        claimed=result.rowcount == 1,
        item_count=item_count,
    )
