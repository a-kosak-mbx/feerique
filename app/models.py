from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


SERVICE_NAMES = {"full": "Полный образ", "makeup": "Макияж", "hair": "Укладка"}
SERVICE_DURATIONS = {"full": 90, "makeup": 45, "hair": 45}
ServiceCode = Literal["full", "makeup", "hair"]
Duration = Annotated[int, Field(ge=5, le=720)]
Name = Annotated[str, Field(min_length=1, max_length=80)]
Title = Annotated[str, Field(min_length=1, max_length=100)]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class ServiceInput(Input):
    code: ServiceCode
    duration: Duration
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    enabled: bool = True


class EventInput(Input):
    title: Title
    location: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=1000)
    event_date: date
    timezone: str = Field(default="Europe/Moscow", max_length=64)
    currency: str = Field(default="RUB", pattern=r"^[A-Z]{3}$")
    published: bool = False
    services: list[ServiceInput] = Field(min_length=3, max_length=3)

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Укажите часовой пояс IANA, например Europe/Moscow.") from None
        return value

    @field_validator("services")
    @classmethod
    def distinct_services(cls, value: list[ServiceInput]) -> list[ServiceInput]:
        if len({service.code for service in value}) != len(SERVICE_NAMES):
            raise ValueError("Настройте каждую из трёх услуг один раз.")
        return value


class EventCopy(Input):
    title: Title
    event_date: date


class MasterInput(Input):
    name: Name
    role: Annotated[str, Field(min_length=1, max_length=80)]


class TeamInput(Input):
    name: str = Field(default="", max_length=160)
    master_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=2)

    @field_validator("master_ids")
    @classmethod
    def distinct_masters(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("Выберите разных мастеров.")
        return value


class SlotInput(Input):
    team_id: int = Field(gt=0)
    service: ServiceCode
    local_start: datetime
    duration: Duration

    @field_validator("local_start")
    @classmethod
    def minute_precision(cls, value: datetime) -> datetime:
        if value.tzinfo is not None or value.second or value.microsecond:
            raise ValueError("Укажите местное время с точностью до минуты.")
        return value


class BookingInput(Input):
    slot_id: int = Field(gt=0)
    slot_version: int = Field(gt=0)
    first_name: Name
    last_name: Name
    request_key: UUID


class PhotoInput(Input):
    url: str = Field(min_length=1, max_length=160)


class LoginInput(Input):
    model_config = ConfigDict(str_strip_whitespace=False)

    password: str = Field(min_length=1, max_length=256)
