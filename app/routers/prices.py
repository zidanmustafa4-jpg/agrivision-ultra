"""
راوتر أسعار السوق اليومية: جلب آخر سعر لكل محصول، جلب السجل التاريخي،
إضافة/تحديث سعر اليوم، وتحديث جماعي (refresh) لمحاكاة تغيّر السوق.
"""

import random
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_roles
from app.models import Crop, CropDailyPrice, MarketStatus, PriceTrend, User, UserRole
from app.schemas import CropPriceCreate, CropPriceOut, CropPriceWithCropOut

router = APIRouter(prefix="/api/prices", tags=["أسعار السوق - Market Prices"])


def _build_price_with_crop(price: CropDailyPrice) -> CropPriceWithCropOut:
    return CropPriceWithCropOut(
        id=price.id,
        crop_id=price.crop_id,
        price_date=price.price_date,
        price=float(price.price),
        change_percent=float(price.change_percent),
        trend=price.trend,
        high_price=float(price.high_price) if price.high_price is not None else None,
        low_price=float(price.low_price) if price.low_price is not None else None,
        status=price.status,
        crop_code=price.crop.code,
        crop_name_ar=price.crop.name_ar,
        crop_emoji=price.crop.emoji,
    )


@router.get("", response_model=list[CropPriceWithCropOut])
def list_latest_prices(db: Session = Depends(get_db)):
    """
    إرجاع آخر سعر مسجّل لكل محصول (مطابق لتبويب "أسعار السوق" في الواجهة).
    إذا لم يوجد سعر مسجّل لمحصول، يتم تجاهله من القائمة.
    """
    crops = db.query(Crop).filter(Crop.is_active.is_(True)).all()
    results: list[CropPriceWithCropOut] = []
    for crop in crops:
        latest_price = (
            db.query(CropDailyPrice)
            .filter(CropDailyPrice.crop_id == crop.id)
            .order_by(desc(CropDailyPrice.price_date))
            .first()
        )
        if latest_price:
            results.append(_build_price_with_crop(latest_price))
    return results


@router.get("/{crop_code}", response_model=list[CropPriceOut])
def get_price_history(
    crop_code: str,
    days: int = 30,
    db: Session = Depends(get_db),
):
    """جلب السجل التاريخي لأسعار محصول معيّن خلال عدد الأيام المحدد (افتراضياً 30 يوم)."""
    crop = db.query(Crop).filter(Crop.code == crop_code).first()
    if not crop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="المحصول غير موجود")

    since_date = date.today() - timedelta(days=days)
    history = (
        db.query(CropDailyPrice)
        .filter(CropDailyPrice.crop_id == crop.id, CropDailyPrice.price_date >= since_date)
        .order_by(CropDailyPrice.price_date)
        .all()
    )
    return history


@router.post(
    "",
    response_model=CropPriceOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(UserRole.admin, UserRole.agronomist))],
)
def upsert_today_price(payload: CropPriceCreate, db: Session = Depends(get_db)):
    """
    إضافة أو تحديث سعر اليوم لمحصول معيّن (مسموح فقط للأدمن وخبير الزراعة).
    يحدد حالة السوق (ممتاز/مستقر/حذر) تلقائياً بناءً على نسبة التغيّر.
    """
    crop = db.query(Crop).filter(Crop.code == payload.crop_code).first()
    if not crop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="المحصول غير موجود")

    price_date = payload.price_date or date.today()
    trend = PriceTrend.up if payload.change_percent > 0 else (
        PriceTrend.down if payload.change_percent < 0 else PriceTrend.stable
    )
    market_status = (
        MarketStatus.excellent
        if payload.change_percent > 5
        else MarketStatus.caution if payload.change_percent < -5 else MarketStatus.stable
    )

    existing = (
        db.query(CropDailyPrice)
        .filter(CropDailyPrice.crop_id == crop.id, CropDailyPrice.price_date == price_date)
        .first()
    )
    if existing:
        existing.price = payload.price
        existing.change_percent = payload.change_percent
        existing.trend = trend
        existing.high_price = payload.high_price
        existing.low_price = payload.low_price
        existing.status = market_status
        db.commit()
        db.refresh(existing)
        return existing

    new_price = CropDailyPrice(
        crop_id=crop.id,
        price_date=price_date,
        price=payload.price,
        change_percent=payload.change_percent,
        trend=trend,
        high_price=payload.high_price,
        low_price=payload.low_price,
        status=market_status,
        source="manual",
    )
    db.add(new_price)
    db.commit()
    db.refresh(new_price)
    return new_price


@router.post(
    "/refresh",
    response_model=list[CropPriceWithCropOut],
    dependencies=[Depends(require_roles(UserRole.admin, UserRole.agronomist))],
)
def refresh_prices(db: Session = Depends(get_db)):
    """
    تحديث جماعي لأسعار اليوم لكل المحاصيل بمحاكاة تقلب السوق (±5%) حول السعر
    الأساسي لكل محصول — يطابق منطق refreshPrices() في الواجهة الأمامية.
    يُستخدم عند عدم توفر تغذية بيانات حية من بورصة سلع حقيقية.
    """
    crops = db.query(Crop).filter(Crop.is_active.is_(True)).all()
    today = date.today()
    results: list[CropPriceWithCropOut] = []

    for crop in crops:
        change_percent = round(random.uniform(-5, 5), 1)
        new_price_value = round(float(crop.base_price) * (1 + change_percent / 100), 2)
        trend = PriceTrend.up if change_percent > 0 else (
            PriceTrend.down if change_percent < 0 else PriceTrend.stable
        )
        market_status = (
            MarketStatus.excellent
            if change_percent > 5
            else MarketStatus.caution if change_percent < -5 else MarketStatus.stable
        )

        existing = (
            db.query(CropDailyPrice)
            .filter(CropDailyPrice.crop_id == crop.id, CropDailyPrice.price_date == today)
            .first()
        )
        if existing:
            existing.price = new_price_value
            existing.change_percent = change_percent
            existing.trend = trend
            existing.high_price = round(new_price_value * 1.15, 2)
            existing.low_price = round(new_price_value * 0.85, 2)
            existing.status = market_status
            record = existing
        else:
            record = CropDailyPrice(
                crop_id=crop.id,
                price_date=today,
                price=new_price_value,
                change_percent=change_percent,
                trend=trend,
                high_price=round(new_price_value * 1.15, 2),
                low_price=round(new_price_value * 0.85, 2),
                status=market_status,
                source="simulated",
            )
            db.add(record)

        db.flush()
        results.append(_build_price_with_crop(record))

    db.commit()
    return results
