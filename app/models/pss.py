import enum
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import (
    Integer, String, Numeric, DateTime, Boolean,
    ForeignKey, Enum as SAEnum, SmallInteger, JSON
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from core.database import Base


class Airport(Base):
    __tablename__ = "airports"

    iata_code: Mapped[str] = mapped_column(String(3), primary_key=True)
    icao_code: Mapped[Optional[str]] = mapped_column(String(4))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    country: Mapped[str] = mapped_column(String(2), nullable=False)
    timezone: Mapped[str] = mapped_column(String(50), default="UTC")
    latitude: Mapped[Optional[float]] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Optional[float]] = mapped_column(Numeric(9, 6))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Aircraft(Base):
    __tablename__ = "aircraft"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    iata_code: Mapped[str] = mapped_column(String(3), unique=True, nullable=False)
    icao_code: Mapped[Optional[str]] = mapped_column(String(4))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    total_seats: Mapped[int] = mapped_column(Integer, nullable=False)
    economy_seats: Mapped[int] = mapped_column(Integer, default=0)
    premium_eco_seats: Mapped[int] = mapped_column(Integer, default=0)
    business_seats: Mapped[int] = mapped_column(Integer, default=0)
    first_seats: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TripType(str, enum.Enum):
    OW = "OW"  #One Way
    RT = "RT"  #Round Trip
    MC = "MC"  #Multi City


class PNRStatus(str, enum.Enum):
    HELD = "HELD" #Temporairement reserve sans payment
    CONFIRMED = "CONFIRMED" #Reserve avec paiement
    TICKETED = "TICKETED" #Billet emise
    CANCELLED = "CANCELLED" #Annulé
    EXPIRED = "EXPIRED" #Expire


class PassengerType(str, enum.Enum):
    ADT = "ADT" #Adulte
    CHD = "CHD" #Enfant
    INF = "INF" #Bébé


class BookingStatus(str, enum.Enum):
    HELD = "HELD" #Temporairement reserve sans paiement
    CONFIRMED = "CONFIRMED" #Reserve avec paiement
    TICKETED = "TICKETED" #Billet emise
    CANCELLED = "CANCELLED" #Annulé


class PaymentStatus(str, enum.Enum):
    PENDING = "PENDING" #En attente
    SUCCESS = "SUCCESS" #Succes
    FAILED = "FAILED" #Echec
    REFUNDED = "REFUNDED" #Rembourse
    CANCELLED = "CANCELLED" #Annulé


class TicketStatus(str, enum.Enum):
    ISSUED = "ISSUED" #Emise
    USED = "USED" #Utilisée
    CANCELLED = "CANCELLED" #Annulée
    REFUNDED = "REFUNDED" #Remboursée
    VOID = "VOID" #Annulée


class CabinClass(str, enum.Enum):
    Economy = "Economy" #Classe économique
    PremiumEconomy = "PremiumEconomy" #Classe économique premium
    Business = "Business" #Classe affaires
    First = "First" #Première classe


class SeatStatus(str, enum.Enum):
    AVAILABLE = "AVAILABLE" #Disponible
    LOCKED = "LOCKED" #Reserve
    OCCUPIED = "OCCUPIED" #Occupe
    BLOCKED = "BLOCKED" #Bloque


class FareRule(Base):
    __tablename__ = "fare_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Identifiants
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    fare_class: Mapped[str] = mapped_column(String(1), nullable=False)
    cabin_class: Mapped[str] = mapped_column(SAEnum(CabinClass, name="cabin_class"), nullable=False)
    airline_code: Mapped[str] = mapped_column(String(2), nullable=False)
    # Remboursabilité
    refundable: Mapped[bool] = mapped_column(Boolean, default=False)
    cancellation_fee_before_dept: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    cancellation_fee_after_dept: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    no_show_fee: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    # Modifiabilité
    changeable: Mapped[bool] = mapped_column(Boolean, default=False)
    change_fee_before_dept: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    change_fee_after_dept: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    # Bagages
    cabin_baggage_kg: Mapped[int] = mapped_column(Integer, default=7)
    checked_bags: Mapped[int] = mapped_column(Integer, default=0)
    baggage_weight_kg: Mapped[int] = mapped_column(Integer, default=23)
    # Conditions
    advance_purchase_days: Mapped[int] = mapped_column(Integer, default=0)
    min_stay_days: Mapped[int] = mapped_column(Integer, default=0)
    max_stay_days: Mapped[int] = mapped_column(Integer, default=365)
    # Avantages
    free_seat_selection: Mapped[bool] = mapped_column(Boolean, default=False)
    priority_boarding: Mapped[bool] = mapped_column(Boolean, default=False)
    lounge_access: Mapped[bool] = mapped_column(Boolean, default=False)
    is_upgradeable: Mapped[bool] = mapped_column(Boolean, default=False)
    mileage_accrual_pct: Mapped[int] = mapped_column(Integer, default=50)
    # Tarifs pax
    child_discount_pct: Mapped[float] = mapped_column(Numeric(5, 2), default=33)
    infant_flat_fee: Mapped[float] = mapped_column(Numeric(10, 2), default=52000)
    # Description
    conditions_summary: Mapped[Optional[str]] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PNR(Base):
    __tablename__ = "pnr"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pnr_code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    type_trip: Mapped[str] = mapped_column(SAEnum(TripType, name="trip_type"), nullable=False)
    status: Mapped[str] = mapped_column(SAEnum(PNRStatus, name="pnr_status"), default="HELD")
    cabin_class: Mapped[str] = mapped_column(SAEnum(CabinClass, name="cabin_class"), default="Economy")
    currency: Mapped[str] = mapped_column(String(3), default="XOF")
    base_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    tax_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    total_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    hold_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ticketed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancellation_reason: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    passengers: Mapped[list["Passenger"]] = relationship("Passenger", back_populates="pnr", cascade="all, delete-orphan")
    booking_items: Mapped[list["BookingItem"]] = relationship("BookingItem", back_populates="pnr", cascade="all, delete-orphan")
    payments: Mapped[list["Payment"]] = relationship("Payment", back_populates="pnr")


class Passenger(Base):
    __tablename__ = "passengers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pnr_id: Mapped[int] = mapped_column(Integer, ForeignKey("pnr.id", ondelete="CASCADE"))
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    passenger_type: Mapped[str] = mapped_column(SAEnum(PassengerType, name="passenger_type"))
    date_of_birth: Mapped[datetime] = mapped_column(DateTime)
    gender: Mapped[Optional[str]] = mapped_column(SAEnum("M", "F", "U", name="gender", create_type=False), default="U")
    nationality: Mapped[Optional[str]] = mapped_column(String(2))
    passport_number: Mapped[Optional[str]] = mapped_column(String(30))
    passport_expiry: Mapped[Optional[datetime]] = mapped_column(DateTime)
    passport_country: Mapped[Optional[str]] = mapped_column(String(2))
    associated_adult_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("passengers.id"))
    ffp_number: Mapped[Optional[str]] = mapped_column(String(30))
    ffp_airline: Mapped[Optional[str]] = mapped_column(String(2))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    pnr: Mapped["PNR"] = relationship("PNR", back_populates="passengers")


class BookingItem(Base):
    __tablename__ = "booking_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pnr_id: Mapped[int] = mapped_column(Integer, ForeignKey("pnr.id", ondelete="CASCADE"))
    passenger_id: Mapped[int] = mapped_column(Integer, ForeignKey("passengers.id", ondelete="CASCADE"))
    flight_id: Mapped[int] = mapped_column(Integer, ForeignKey("flights.id"))
    segment_index: Mapped[int] = mapped_column(SmallInteger, default=0)
    cabin_class: Mapped[str] = mapped_column(SAEnum(CabinClass, name="cabin_class"))
    fare_class: Mapped[str] = mapped_column(String(1), default="Y")
    origin: Mapped[str] = mapped_column(String(3))
    destination: Mapped[str] = mapped_column(String(3))
    departure_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    arrival_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fare_amount: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    tax_amount: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    total_amount: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    status: Mapped[str] = mapped_column(SAEnum(BookingStatus, name="booking_status"), default="HELD")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    pnr: Mapped["PNR"] = relationship("PNR", back_populates="booking_items")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pnr_id: Mapped[int] = mapped_column(Integer, ForeignKey("pnr.id", ondelete="CASCADE"))
    payment_provider: Mapped[str] = mapped_column(String(50), default="stripe")
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    provider_intent_id: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    payment_method: Mapped[Optional[str]] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(SAEnum(PaymentStatus, name="payment_status"), default="PENDING")
    failure_code: Mapped[Optional[str]] = mapped_column(String(50))
    failure_message: Mapped[Optional[str]] = mapped_column(String(500))
    refunded_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    webhook_received_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    pnr: Mapped["PNR"] = relationship("PNR", back_populates="payments")


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pnr_id: Mapped[int] = mapped_column(Integer, ForeignKey("pnr.id", ondelete="CASCADE"))
    passenger_id: Mapped[int] = mapped_column(Integer, ForeignKey("passengers.id"))
    booking_item_id: Mapped[int] = mapped_column(Integer, ForeignKey("booking_items.id"))
    payment_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("payments.id"))
    ticket_number: Mapped[str] = mapped_column(String(25), unique=True)
    coupon_number: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(SAEnum(TicketStatus, name="ticket_status"), default="ISSUED")
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Flight(Base):
    __tablename__ = "flights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    flight_number: Mapped[str] = mapped_column(String(10))
    airline_code: Mapped[str] = mapped_column(String(2))
    origin: Mapped[str] = mapped_column(String(3), ForeignKey("airports.iata_code"))
    destination: Mapped[str] = mapped_column(String(3), ForeignKey("airports.iata_code"))
    departure_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    arrival_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    aircraft_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("aircraft.id"))
    status: Mapped[str] = mapped_column(String(20), default="SCHEDULED")
    # Economy
    eco_capacity: Mapped[int] = mapped_column(Integer, default=0)
    eco_available: Mapped[int] = mapped_column(Integer, default=0)
    eco_base_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    # Premium Economy
    premium_eco_capacity: Mapped[int] = mapped_column(Integer, default=0)
    premium_eco_available: Mapped[int] = mapped_column(Integer, default=0)
    premium_eco_base_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    # Business
    biz_capacity: Mapped[int] = mapped_column(Integer, default=0)
    biz_available: Mapped[int] = mapped_column(Integer, default=0)
    biz_base_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    # First
    first_capacity: Mapped[int] = mapped_column(Integer, default=0)
    first_available: Mapped[int] = mapped_column(Integer, default=0)
    first_base_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    origin_airport: Mapped["Airport"] = relationship("Airport", foreign_keys=[origin])
    destination_airport: Mapped["Airport"] = relationship("Airport", foreign_keys=[destination])
    aircraft: Mapped[Optional["Aircraft"]] = relationship("Aircraft")
    seats: Mapped[list["Seat"]] = relationship("Seat", back_populates="flight", cascade="all, delete-orphan")


class Seat(Base):
    __tablename__ = "seats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    flight_id: Mapped[int] = mapped_column(Integer, ForeignKey("flights.id", ondelete="CASCADE"), nullable=False)
    seat_number: Mapped[str] = mapped_column(String(5), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    seat_letter: Mapped[str] = mapped_column(String(1), nullable=False)
    cabin_class: Mapped[str] = mapped_column(SAEnum(CabinClass, name="cabin_class"), nullable=False)
    is_window: Mapped[bool] = mapped_column(Boolean, default=False)
    is_aisle: Mapped[bool] = mapped_column(Boolean, default=False)
    is_middle: Mapped[bool] = mapped_column(Boolean, default=False)
    is_extra_legroom: Mapped[bool] = mapped_column(Boolean, default=False)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(
        SAEnum(SeatStatus, name="seat_status"), default=SeatStatus.AVAILABLE.value
    )
    locked_by_pnr: Mapped[Optional[str]] = mapped_column(String(10))
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    flight: Mapped["Flight"] = relationship("Flight", back_populates="seats")
