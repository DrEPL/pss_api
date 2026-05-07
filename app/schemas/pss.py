import uuid
from datetime import date, datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, Field, field_validator
from models.pss import PassengerType, CabinClass, TripType


# ── Auth ──────────────────────────────────────────────────────────────────────

class UserCreate(BaseModel):
    email: EmailStr
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=8)
    full_name: Optional[str] = None
    agency_code: Optional[str] = None


class UserLogin(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    username: str
    full_name: Optional[str]
    is_admin: bool
    created_at: datetime

    class Config:
        from_attributes = True


# ── Reference Data ────────────────────────────────────────────────────────────

class AirportOut(BaseModel):
    iata_code: str
    icao_code: Optional[str]
    name: str
    city: str
    country: str
    timezone: str
    latitude: Optional[float]
    longitude: Optional[float]

    class Config:
        from_attributes = True


class AircraftOut(BaseModel):
    id: int
    iata_code: str
    icao_code: Optional[str]
    name: str
    total_seats: int
    economy_seats: int
    business_seats: int
    first_seats: int

    class Config:
        from_attributes = True


# ── Flights ───────────────────────────────────────────────────────────────────

class FlightSearchParams(BaseModel):
    origin: str = Field(..., min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    destination: str = Field(..., min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    date: date
    cabin_class: Optional[str] = Field(
        default=None,
        description="Filtre cabine : 'Economy' (Economy + PremiumEconomy) | 'Business' (Business + First) | absent = toutes classes"
    )
    adults: int = Field(1, ge=1, le=9)
    children: int = Field(0, ge=0, le=8)
    infants: int = Field(0, ge=0, le=4)

class CabinOffer(BaseModel):
    """Offre tarifaire pour une classe de cabine donnée."""
    offer_id: str
    cabin_class: str
    available_seats: int
    price_per_adult: float
    price_per_child: float
    price_per_infant: float
    total_price: float   # ADT*p_adt + CHD*p_chd + INF*p_inf
    currency: str = "XOF"


class FlightOut(BaseModel):
    id: int
    flight_number: str
    airline_code: str
    origin: str
    destination: str
    departure_time: datetime
    arrival_time: datetime
    duration_minutes: int
    status: str
    offers: list[CabinOffer]  # une offre par classe disponible

    # Nested reference data
    origin_airport: Optional[AirportOut] = None
    destination_airport: Optional[AirportOut] = None
    aircraft: Optional[AircraftOut] = None

    class Config:
        from_attributes = True


# ── Passengers ────────────────────────────────────────────────────────────────

class PassengerCreate(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)
    passenger_type: PassengerType
    date_of_birth: date
    gender: Optional[str] = "U"
    nationality: Optional[str] = Field(None, min_length=2, max_length=2)
    passport_number: Optional[str] = None
    passport_expiry: Optional[date] = None
    passport_country: Optional[str] = Field(None, min_length=2, max_length=2)
    associated_adult_id: Optional[int] = None  # required for INF
    ffp_number: Optional[str] = None
    ffp_airline: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None

    @field_validator("associated_adult_id")
    @classmethod
    def inf_needs_adult(cls, v, info):
        if info.data.get("passenger_type") == PassengerType.INF and v is None:
            raise ValueError("Un bébé (INF) doit avoir un adulte associé (associated_adult_id)")
        return v


class PassengerUpdate(BaseModel):
    """Schéma pour la mise à jour des informations d'un passager (APIS). Le type de passager ne peut pas être modifié."""
    first_name: Optional[str] = Field(None, min_length=1, max_length=100)
    last_name: Optional[str] = Field(None, min_length=1, max_length=100)
    date_of_birth: Optional[date] = None
    gender: Optional[str] = None
    nationality: Optional[str] = Field(None, min_length=2, max_length=2)
    passport_number: Optional[str] = None
    passport_expiry: Optional[date] = None
    passport_country: Optional[str] = Field(None, min_length=2, max_length=2)
    ffp_number: Optional[str] = None
    ffp_airline: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None


class PassengerOut(PassengerCreate):
    id: int
    pnr_id: int
    created_at: datetime

    class Config:
        from_attributes = True


# ── Segments ──────────────────────────────────────────────────────────────────

class SegmentCreate(BaseModel):
    flight_id: int


class BookingItemOut(BaseModel):
    """Résumé d'un segment (vol + passager) tel que stocké dans booking_items."""
    segment_index: int
    flight_id: int
    origin: str
    destination: str
    departure_time: datetime
    arrival_time: datetime
    cabin_class: str
    fare_amount: float
    tax_amount: float
    total_amount: float
    status: str

    class Config:
        from_attributes = True


# ── Booking ────────────────────────────────────────────────────────────────────────────────────

class BookingCreate(BaseModel):
    type_trip: TripType
    segments: list[SegmentCreate] = Field(..., min_length=1, max_length=10)
    passengers: list[PassengerCreate] = Field(..., min_length=1, max_length=9)
    cabin_class: CabinClass = CabinClass.Economy   # classe exacte (Economy|PremiumEconomy|Business|First)
    currency: str = Field("XOF", min_length=3, max_length=3)
    idempotency_key: Optional[str] = None

    @field_validator("passengers")
    @classmethod
    def validate_passenger_mix(cls, passengers):
        adults = [p for p in passengers if p.passenger_type == PassengerType.ADT]
        infants = [p for p in passengers if p.passenger_type == PassengerType.INF]
        if not adults:
            raise ValueError("Au moins un adulte (ADT) est requis")
        if len(infants) > len(adults):
            raise ValueError("Impossible d'avoir plus de bébés (INF) que d'adultes (ADT)")
        return passengers

    @field_validator("segments")
    @classmethod
    def validate_segments(cls, segments, info):
        """Valide le nombre de segments selon le type de voyage."""
        type_trip = info.data.get("type_trip")
        n = len(segments)

        if type_trip == TripType.OW:
            if n != 1:
                raise ValueError("Un vol aller simple (OW) doit avoir exactement 1 segment")
        elif type_trip == TripType.RT:
            if n != 2:
                raise ValueError("Un aller-retour (RT) doit avoir exactement 2 segments")
        elif type_trip == TripType.MC:
            if n < 2:
                raise ValueError("Un voyage multi-villes (MC) doit avoir au moins 2 segments")
        
        return segments


class BookingOut(BaseModel):
    pnr: str
    status: str
    type_trip: str
    cabin_class: str
    currency: str
    base_amount: float
    tax_amount: float
    total_amount: float
    hold_expires_at: Optional[datetime]
    passengers: list[PassengerOut]
    segments: list[BookingItemOut] = []  # segments distincts (un par vol, sans doublons passager)
    created_at: datetime

    class Config:
        from_attributes = True


# ── Payment ───────────────────────────────────────────────────────────────────

class PaymentInitRequest(BaseModel):
    pnr: str = Field(..., min_length=6, max_length=10)
    payment_method: str = Field("card", description="card | bank_transfer | wallet")
    idempotency_key: Optional[str] = None


class PaymentIntentOut(BaseModel):
    payment_id: int
    payment_intent_id: str
    client_secret: Optional[str]
    amount: float
    currency: str
    status: str


# ── Seats ─────────────────────────────────────────────────────────────────────

class SeatAssignRequest(BaseModel):
    pnr: str
    passenger_id: int
    segment_index: int = Field(0, ge=0)
    seat_number: str = Field(..., min_length=2, max_length=5, pattern=r"^\d{1,2}[A-Z]$")


class SeatOut(BaseModel):
    id: int
    seat_number: str
    row_number: int
    seat_letter: str
    cabin_class: str
    is_window: bool
    is_aisle: bool
    is_extra_legroom: bool
    status: str


# ── Ticket ────────────────────────────────────────────────────────────────────

class TicketOut(BaseModel):
    id: int
    ticket_number: str
    pnr: str
    passenger_id: int
    booking_item_id: int
    status: str
    issued_at: datetime

    class Config:
        from_attributes = True





# -- Fare Rules ----------------------------------------------------------------

class FareRuleOut(BaseModel):
    id: int
    name: str
    fare_class: str
    cabin_class: str
    airline_code: str
    refundable: bool
    cancellation_fee_before_dept: float
    cancellation_fee_after_dept: float
    no_show_fee: float
    changeable: bool
    change_fee_before_dept: float
    change_fee_after_dept: float
    cabin_baggage_kg: int
    checked_bags: int
    baggage_weight_kg: int
    advance_purchase_days: int
    min_stay_days: int
    max_stay_days: int
    free_seat_selection: bool
    priority_boarding: bool
    lounge_access: bool
    is_upgradeable: bool
    mileage_accrual_pct: int
    child_discount_pct: float
    infant_flat_fee: float
    conditions_summary: Optional[str]

    class Config:
        from_attributes = True


# -- After-Sales ---------------------------------------------------------------

class RefundLineItem(BaseModel):
    flight_number: str
    origin: str
    destination: str
    departure_time: datetime
    passenger_name: str
    fare_paid: float
    tax_paid: float
    cancellation_fee: float
    refund_amount: float
    note: str


class RefundQuoteOut(BaseModel):
    pnr_code: str
    pnr_status: str
    total_paid: float
    total_cancellation_fees: float
    total_refundable: float
    currency: str
    lines: list[RefundLineItem]
    conditions: list[str]


class ExchangeQuoteRequest(BaseModel):
    new_flight_ids: list[int] = Field(..., min_length=1)


class ExchangeLineItem(BaseModel):
    segment_index: int
    old_flight: str
    new_flight: str
    old_fare: float
    new_fare: float
    fare_difference: float
    change_fee: float
    total_cost_for_segment: float


class ExchangeQuoteOut(BaseModel):
    pnr_code: str
    currency: str
    total_fare_difference: float
    total_change_fees: float
    total_amount_due: float
    total_refund_due: float
    lines: list[ExchangeLineItem]
    conditions: list[str]
    requires_payment: bool


class ExchangeConfirmRequest(BaseModel):
    new_flight_ids: list[int] = Field(..., min_length=1)
    accept_fees: bool = Field(..., description="Acceptation explicite des frais par le client")


# -- Fare Rules ----------------------------------------------------------------

class FareRuleOut(BaseModel):
    id: int
    name: str
    fare_class: str
    cabin_class: str
    airline_code: str
    refundable: bool
    cancellation_fee_before_dept: float
    cancellation_fee_after_dept: float
    no_show_fee: float
    changeable: bool
    change_fee_before_dept: float
    change_fee_after_dept: float
    cabin_baggage_kg: int
    checked_bags: int
    baggage_weight_kg: int
    advance_purchase_days: int
    min_stay_days: int
    max_stay_days: int
    free_seat_selection: bool
    priority_boarding: bool
    lounge_access: bool
    is_upgradeable: bool
    mileage_accrual_pct: int
    child_discount_pct: float
    infant_flat_fee: float
    conditions_summary: Optional[str]

    class Config:
        from_attributes = True


# -- After-Sales ---------------------------------------------------------------

class RefundLineItem(BaseModel):
    flight_number: str
    origin: str
    destination: str
    departure_time: datetime
    passenger_name: str
    fare_paid: float
    tax_paid: float
    cancellation_fee: float
    refund_amount: float
    note: str


class RefundQuoteOut(BaseModel):
    pnr_code: str
    pnr_status: str
    total_paid: float
    total_cancellation_fees: float
    total_refundable: float
    currency: str
    lines: list[RefundLineItem]
    conditions: list[str]


class ExchangeQuoteRequest(BaseModel):
    new_flight_ids: list[int] = Field(..., min_length=1)


class ExchangeLineItem(BaseModel):
    segment_index: int
    old_flight: str
    new_flight: str
    old_fare: float
    new_fare: float
    fare_difference: float
    change_fee: float
    total_cost_for_segment: float


class ExchangeQuoteOut(BaseModel):
    pnr_code: str
    currency: str
    total_fare_difference: float
    total_change_fees: float
    total_amount_due: float
    total_refund_due: float
    lines: list[ExchangeLineItem]
    conditions: list[str]
    requires_payment: bool


class ExchangeConfirmRequest(BaseModel):
    new_flight_ids: list[int] = Field(..., min_length=1)
    accept_fees: bool = Field(..., description="Acceptation explicite des frais par le client")
