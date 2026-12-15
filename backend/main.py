import asyncio
import base64
import datetime
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime as DateTime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Annotated

import bcrypt
from bson import ObjectId
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from starlette.websockets import WebSocketDisconnected

from app_icons import ICON_192_PNG_BASE64, ICON_512_PNG_BASE64
from database import (
    database,
    chat_state_collection,
    friend_request_collection,
    message_collection,
    perspective_topic_collection,
    user_collection,
    world_game_collection,
    world_memory_collection,
    world_pet_collection,
)

logger = logging.getLogger(__name__)
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
AUTH_SECRET = os.getenv("AUTH_SECRET", "")
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()
TOKEN_TTL_SECONDS = 12 * 60 * 60
REFRESH_TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60
LOGIN_RATE_LIMIT = 5
LOGIN_RATE_WINDOW_SECONDS = 60
# MVP tích hợp Bot Giá Vàng: ứng dụng giá vàng đẩy tín hiệu sang qua
# POST /api/bot/gold-signal, xác thực bằng header X-Bot-Secret khớp BOT_SECRET.
BOT_SECRET = os.getenv("BOT_SECRET", "").strip()
GOLD_BOT_USERNAME = "goldbot"
GOLD_BOT_DISPLAY_NAME = "Bot Giá Vàng"
GOLD_SIGNALS_ROOM = "gold-signals"
GOLD_SIGNAL_TYPES = {"price", "forecast", "alert"}
# Ticker giá vàng trên thanh trên cùng của Chat (GET /api/gold/ticker):
# lấy GC=F từ Yahoo Chart API giống src/live_price.py của app vàng,
# cache trong bộ nhớ để nhiều người dùng không gọi Yahoo liên tục.
GOLD_TICKER_SOURCE = "Yahoo Chart API (trễ ~10 phút)"
GOLD_TICKER_CACHE_SECONDS = 30
# Việt Nam không có giờ mùa hè nên UTC+7 cố định tương đương Asia/Bangkok,
# tránh phụ thuộc gói tzdata của zoneinfo trên Windows.
VN_TIMEZONE = timezone(timedelta(hours=7), "Asia/Bangkok")
_gold_ticker_cache: dict = {"fetched_at": 0.0, "payload": None}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


# Bot tự sống trong phòng gold-signals: cảnh báo biến động theo ngưỡng,
# bản tin sáng + bình chọn dự đoán hằng ngày, chốt sổ cộng điểm.
# Tắt/mở và nhịp kiểm tra cấu hình qua biến môi trường GOLD_BOT_*.
GOLD_BOT_AUTOMATION_ENABLED = _env_bool("GOLD_BOT_AUTOMATION_ENABLED", True)
GOLD_BOT_ALERT_INTERVAL_SECONDS = max(10, _env_int("GOLD_BOT_ALERT_INTERVAL_SECONDS", 300))
GOLD_BOT_MORNING_BRIEF_TIME = os.getenv("GOLD_BOT_MORNING_BRIEF_TIME", "08:00").strip() or "08:00"
GOLD_BOT_MORNING_CATCHUP = _env_bool("GOLD_BOT_MORNING_CATCHUP", True)
GOLD_DAILY_POLL_QUESTION = "Phiên tới giá vàng tăng hay giảm?"
GOLD_DAILY_POLL_OPTIONS = (("up", "Tăng"), ("down", "Giảm"), ("flat", "Đi ngang"))
GOLD_PREDICTION_POINTS = 10
GOLD_DIRECTION_THRESHOLD_PCT = 0.1
gold_bot_state_collection = database["gold_bot_state"]
gold_prediction_score_collection = database["gold_prediction_scores"]
# Story ảnh 24 giờ: ảnh lưu thẳng trong MongoDB (binary) vì đĩa
# container Railway không bền — redeploy là mất file trong uploads/.
story_collection = database["stories"]
STORY_TTL_SECONDS = 24 * 60 * 60
MAX_STORY_IMAGE_BYTES = 1536 * 1024  # 1.5 MB sau khi client đã nén
MAX_ACTIVE_STORIES_PER_USER = 20
MAX_STORY_CAPTION_LENGTH = 200
# Bảng tin (bài đăng lâu dài, khác story 24 giờ): ảnh cũng lưu binary
# trong MongoDB vì cùng lý do đĩa container không bền. Bình luận tách
# collection riêng để bài đông bình luận không phình một document;
# lượt thích là mảng username trong bài (toggle nguyên tử $addToSet/$pull).
feed_post_collection = database["feed_posts"]
feed_comment_collection = database["feed_comments"]
MAX_FEED_IMAGE_BYTES = 1536 * 1024  # 1.5 MB sau khi client đã nén
MAX_FEED_CAPTION_LENGTH = 2000
MAX_FEED_COMMENT_LENGTH = 500
MAX_FEED_POSTS_PER_DAY = 30  # cửa sổ trượt 24 giờ, chống spam
MAX_FEED_COMMENTS_PER_HOUR = 60
FEED_PAGE_SIZE_DEFAULT = 10
FEED_PAGE_SIZE_MAX = 30
# Bộ biểu tượng cảm xúc kiểu Facebook cho bảng tin + story.
REACTION_TYPES = ("like", "love", "care", "haha", "wow", "sad", "angry")
# Ảnh bìa/avatar trang cá nhân lưu binary MongoDB như story/feed.
profile_media_collection = database["profile_media"]
MAX_PROFILE_IMAGE_BYTES = 1536 * 1024
# Video ngắn kiểu TikTok trong bảng tin: binary MongoDB như ảnh.
# Atlas M0 chỉ 512 MB nên giới hạn chặt: tối đa 8 MB + 60 giây/video,
# client quay ở độ phân giải/bitrate thấp và tự kiểm tra trước khi gửi.
MAX_FEED_VIDEO_BYTES = 8 * 1024 * 1024
MAX_FEED_VIDEO_SECONDS = 60
FEED_VIDEO_TYPES = {
    "video/mp4": lambda data: len(data) >= 8 and data[4:8] == b"ftyp",
    "video/webm": lambda data: data.startswith(b"\x1a\x45\xdf\xa3"),
    "video/quicktime": lambda data: len(data) >= 8 and data[4:8] == b"ftyp",
}
REACTION_EMOJI = {
    "like": "👍", "love": "❤️", "care": "🥰", "haha": "😆",
    "wow": "😮", "sad": "😢", "angry": "😡",
}
# Thông báo đẩy Web Push (VAPID): khóa ưu tiên biến môi trường
# VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY/VAPID_SUBJECT; chưa cấu hình thì
# tự sinh một lần và lưu MongoDB để Railway không cần cấu hình thêm.
# Khóa riêng KHÔNG bao giờ trả ra API hay ghi log.
push_subscription_collection = database["push_subscriptions"]
push_config_collection = database["push_config"]
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip()
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "").strip() or "mailto:admin@karatchat.app"
PUSH_TTL_SECONDS = 24 * 60 * 60
PUSH_CALL_TTL_SECONDS = 60
MAX_PUSH_SUBSCRIPTIONS_PER_USER = 10
# Theo dõi người dùng (một chiều, khác kết bạn hai chiều).
follow_collection = database["follows"]
# Cảnh báo giá vàng cá nhân: mốc GC=F (USD/oz), bot nhắn riêng + push.
gold_alert_collection = database["gold_alerts"]
MAX_GOLD_ALERTS_PER_USER = 20
GOLD_ALERT_DIRECTIONS = {"above", "below"}
FEED_COMMENTS_PAGE_SIZE_DEFAULT = 50
FEED_COMMENTS_PAGE_SIZE_MAX = 100
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "chat-app"
UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
bearer_scheme = HTTPBearer(auto_error=False)

if not AUTH_SECRET:
    if os.getenv("ENVIRONMENT", "").lower() == "production":
        raise RuntimeError("AUTH_SECRET must be configured before production startup.")
    AUTH_SECRET = secrets.token_urlsafe(48)
    logger.warning("AUTH_SECRET is not configured; sessions will expire when the server restarts.")
elif len(AUTH_SECRET.encode("utf-8")) < 32:
    raise RuntimeError("AUTH_SECRET must be at least 32 bytes.")

if bool(ADMIN_USERNAME) != bool(ADMIN_PASSWORD):
    raise RuntimeError("Set both ADMIN_USERNAME and ADMIN_PASSWORD to enable the admin account.")
if ADMIN_USERNAME and not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", ADMIN_USERNAME):
    raise RuntimeError("ADMIN_USERNAME must use 3-30 letters, numbers, dots, dashes or underscores.")
if ADMIN_PASSWORD and (len(ADMIN_PASSWORD) < 8 or len(ADMIN_PASSWORD.encode("utf-8")) > 72):
    raise RuntimeError("ADMIN_PASSWORD must be between 8 and 72 UTF-8 bytes.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    automation_task = None
    try:
        await user_collection.create_index("username", unique=True)
        await user_collection.create_index("phone", unique=True, sparse=True)
        await friend_request_collection.create_index(
            [("sender", 1), ("recipient", 1)], unique=True
        )
        await message_collection.create_index([("room", 1), ("_id", -1)])
        await message_collection.create_index([("room", 1), ("sender", 1), ("_id", -1)])
        await world_pet_collection.create_index("room", unique=True)
        # TTL: Mongo tự xóa story khi qua expires_at (lọc khi đọc vẫn là
        # chốt chính vì TTL dọn theo chu kỳ ~60 giây).
        await story_collection.create_index("expires_at", expireAfterSeconds=0)
        await story_collection.create_index([("username", 1), ("created_at", -1)])
        # Bảng tin: phân trang cursor theo _id giảm dần (ObjectId tăng
        # theo thời gian) + đếm bài/ngày theo người đăng.
        await feed_post_collection.create_index([("created_at", -1)])
        await feed_post_collection.create_index([("username", 1), ("created_at", -1)])
        await feed_comment_collection.create_index([("post_id", 1), ("created_at", 1)])
        await feed_comment_collection.create_index([("username", 1), ("created_at", -1)])
        await profile_media_collection.create_index(
            [("username", 1), ("kind", 1)], unique=True
        )
        await push_subscription_collection.create_index(
            [("username", 1), ("endpoint", 1)], unique=True
        )
        await push_subscription_collection.create_index("endpoint")
        await follow_collection.create_index(
            [("follower", 1), ("followee", 1)], unique=True
        )
        await follow_collection.create_index("followee")
        await gold_alert_collection.create_index(
            [("username", 1), ("created_at", -1)]
        )
        await gold_alert_collection.create_index([("active", 1), ("symbol", 1)])
        if ADMIN_USERNAME:
            admin = await user_collection.find_one({"username": ADMIN_USERNAME})
            if not admin:
                await user_collection.insert_one({
                    "username": ADMIN_USERNAME,
                    "password": hash_password(ADMIN_PASSWORD),
                    "created_at": datetime.datetime.now(datetime.timezone.utc),
                })
                logger.info("Created the configured admin account.")
        try:
            await ensure_gold_bot_account()
        except Exception:
            # Bot còn được tạo lười ở lần tín hiệu đầu tiên; không chặn khởi động.
            logger.warning("Could not initialize the gold bot account at startup.", exc_info=True)
    except PyMongoError:
        logger.exception("Could not initialize the database.")
        raise
    if GOLD_BOT_AUTOMATION_ENABLED:
        automation_task = asyncio.create_task(gold_bot_automation_loop())
        logger.info(
            "Gold bot automation started (check every %ss, morning brief %s VN).",
            GOLD_BOT_ALERT_INTERVAL_SECONDS,
            GOLD_BOT_MORNING_BRIEF_TIME,
        )
    try:
        yield
    finally:
        if automation_task is not None:
            automation_task.cancel()
            with suppress(asyncio.CancelledError):
                await automation_task


app = FastAPI(title="Realtime Chat", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:8000,http://127.0.0.1:8000,http://localhost:5500,http://127.0.0.1:5500",
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Bot-Secret"],
)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _encode_part(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _create_token(username: str, token_type: str, ttl_seconds: int) -> str:
    now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    payload = _encode_part(json.dumps(
        {"sub": username, "iat": now, "exp": now + ttl_seconds, "typ": token_type},
        separators=(",", ":"),
    ).encode("utf-8"))
    signature = _encode_part(hmac.new(AUTH_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def create_access_token(username: str) -> str:
    return _create_token(username, "access", TOKEN_TTL_SECONDS)


def create_refresh_token(username: str) -> str:
    return _create_token(username, "refresh", REFRESH_TOKEN_TTL_SECONDS)


def _decode_token(token: str, expected_type: str | None) -> str:
    try:
        payload, supplied_signature = token.split(".", 1)
        expected_signature = _encode_part(
            hmac.new(AUTH_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(supplied_signature, expected_signature):
            raise ValueError("Invalid token signature")
        padded_payload = payload + "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded_payload).decode("utf-8"))
        if not isinstance(claims, dict):
            raise ValueError("Invalid token claims")
        # Token cũ (trước nâng cấp) không có claim "typ": vẫn chấp nhận làm access token.
        token_type = claims.get("typ", "access")
        if expected_type is not None and token_type != expected_type:
            raise ValueError("Wrong token type")
        if not isinstance(claims.get("sub"), str) or claims.get("exp", 0) <= int(
            datetime.datetime.now(datetime.timezone.utc).timestamp()
        ):
            raise ValueError("Expired or invalid token")
        return claims["sub"]
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=401, detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn.") from exc


def decode_access_token(token: str) -> str:
    return _decode_token(token, "access")


def decode_refresh_token(token: str) -> str:
    return _decode_token(token, "refresh")


class RefreshTokenSchema(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=4096)


# Giới hạn đăng nhập sai: tối đa LOGIN_RATE_LIMIT lần sai trong cửa sổ trượt.
login_failure_events: dict[str, list[float]] = {}
login_failure_lock = asyncio.Lock()


async def login_is_rate_limited(username: str) -> bool:
    now = time.monotonic()
    async with login_failure_lock:
        recent = [
            ts for ts in login_failure_events.get(username, [])
            if now - ts < LOGIN_RATE_WINDOW_SECONDS
        ]
        login_failure_events[username] = recent
        return len(recent) >= LOGIN_RATE_LIMIT


async def record_login_failure(username: str) -> None:
    now = time.monotonic()
    async with login_failure_lock:
        recent = [
            ts for ts in login_failure_events.get(username, [])
            if now - ts < LOGIN_RATE_WINDOW_SECONDS
        ]
        recent.append(now)
        login_failure_events[username] = recent


async def clear_login_failures(username: str) -> None:
    async with login_failure_lock:
        login_failure_events.pop(username, None)


class AuthSchema(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    password: str = Field(min_length=8, max_length=72)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", value):
            raise ValueError("Tài khoản chỉ được chứa chữ, số, dấu chấm, gạch ngang và gạch dưới.")
        return value

    @field_validator("password")
    @classmethod
    def validate_password_length(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Mật khẩu không được dài quá 72 byte.")
        return value


def normalize_phone_number(value: str) -> str:
    value = value.strip()
    compact = re.sub(r"[\s().-]", "", value)
    if compact.startswith("00"):
        compact = f"+{compact[2:]}"
    if compact.startswith("+"):
        digits = compact[1:]
    else:
        digits = compact
        if digits.startswith("0"):
            digits = f"84{digits[1:]}"
        elif len(digits) in {9, 10}:
            digits = f"84{digits}"
        elif digits.startswith("84"):
            pass
        else:
            raise ValueError("Nhập số Việt Nam bắt đầu bằng 0 hoặc số quốc tế bắt đầu bằng +.")
    if not digits.isdigit() or not 8 <= len(digits) <= 15 or digits.startswith("0"):
        raise ValueError("Số điện thoại không hợp lệ.")
    return f"+{digits}"


class RegisterSchema(AuthSchema):
    phone: str = Field(min_length=8, max_length=24)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_phone_number(value)


class UpdateProfileSchema(BaseModel):
    display_name: str | None = Field(default=None, max_length=60)
    bio: str = Field(default="", max_length=160)
    avatar_url: str = Field(default="", max_length=2048)
    phone: str | None = Field(default=None, max_length=24)

    @field_validator("avatar_url")
    @classmethod
    def validate_avatar_url(cls, value: str) -> str:
        value = value.strip()
        uploaded_image = re.fullmatch(
            r"/uploads/[a-f0-9]{32}\.(?:jpe?g|png|gif|webp)",
            value,
            flags=re.IGNORECASE,
        ) or re.fullmatch(
            r"/api/profile/[A-Za-z0-9_.-]{3,30}/avatar(?:\?v=\d+)?", value
        )
        if value and not value.startswith(("https://", "http://")) and not uploaded_image:
            raise ValueError("Ảnh đại diện phải dùng địa chỉ HTTP hoặc HTTPS.")
        return value

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_phone_number(value) if value.strip() else ""


class FeedCommentSchema(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_FEED_COMMENT_LENGTH)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Bình luận không được để trống.")
        return value


class ReactionSchema(BaseModel):
    reaction: str = Field(min_length=1, max_length=16)

    @field_validator("reaction")
    @classmethod
    def validate_reaction(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in REACTION_TYPES:
            raise ValueError("Biểu tượng cảm xúc không hợp lệ.")
        return value


class PushSubscriptionKeysSchema(BaseModel):
    auth: str = Field(min_length=8, max_length=256)
    p256dh: str = Field(min_length=20, max_length=256)


class PushSubscriptionSchema(BaseModel):
    endpoint: str = Field(min_length=12, max_length=2048)
    keys: PushSubscriptionKeysSchema

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        value = value.strip()
        parsed = urllib.parse.urlparse(value)
        # Push service luôn là HTTPS công khai; chặn endpoint nội bộ
        # để máy chủ không bị lợi dụng gọi vào mạng trong (SSRF).
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Địa chỉ đăng ký thông báo không hợp lệ.")
        host = parsed.hostname.lower()
        if host in {"localhost"} or host.endswith(".local") or host.endswith(".internal"):
            raise ValueError("Địa chỉ đăng ký thông báo không hợp lệ.")
        return value


class PushUnsubscribeSchema(BaseModel):
    endpoint: str = Field(min_length=12, max_length=2048)


class FriendTargetSchema(BaseModel):
    username: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_.-]+$")


class GoldAlertSchema(BaseModel):
    symbol: str = Field(default="GC=F", max_length=16)
    direction: str = Field(min_length=4, max_length=8)
    target_price: float = Field(gt=0, le=1_000_000)
    repeat: bool = False

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        value = value.strip().upper()
        if value not in {"GC=F", "XAUUSD"}:
            raise ValueError("Hiện chỉ hỗ trợ cảnh báo giá vàng thế giới (GC=F).")
        return "GC=F"

    @field_validator("direction")
    @classmethod
    def validate_direction(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in GOLD_ALERT_DIRECTIONS:
            raise ValueError("Điều kiện cảnh báo phải là chạm lên (above) hoặc chạm xuống (below).")
        return value


class FriendRequestSchema(BaseModel):
    phone: str = Field(min_length=8, max_length=24)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_phone_number(value)


class ResetPasswordSchema(BaseModel):
    new_password: str = Field(min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def validate_password_length(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Mật khẩu không được dài quá 72 byte.")
        return value


class WorldMemorySchema(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=500)
    message_id: str | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Kỷ niệm cần có tiêu đề.")
        return value

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str) -> str:
        return value.strip()


class SharedPetCreateSchema(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    species: str = Field(pattern=r"^(cat|dog|rabbit|dragon|capybara)$")
    timezone_offset_minutes: int = Field(default=0, ge=-840, le=840)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Thú cưng cần có tên.")
        return value


class SharedPetActionSchema(BaseModel):
    action: str = Field(pattern=r"^(feed|play|pet|groom)$")
    timezone_offset_minutes: int = Field(default=0, ge=-840, le=840)


class GroupCreateSchema(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    members: list[str] = Field(min_length=1, max_length=49)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Tên nhóm không được để trống.")
        return value

    @field_validator("members")
    @classmethod
    def validate_members(cls, values: list[str]) -> list[str]:
        for username in values:
            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
                raise ValueError("Danh sách thành viên có tài khoản không hợp lệ.")
        return values


class PerspectiveTopicSchema(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    situation: str = Field(min_length=1, max_length=2000)
    initial_thought: str = Field(min_length=1, max_length=1000)

    @field_validator("title", "situation", "initial_thought")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Thông tin không được để trống.")
        return value


class PerspectiveResponseSchema(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)
    assumption: str = Field(default="", max_length=500)
    direction: str = Field(default="", max_length=100)

    @field_validator("answer")
    @classmethod
    def normalize_required_answer(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Câu trả lời không được để trống.")
        return value

    @field_validator("assumption", "direction")
    @classmethod
    def normalize_response_text(cls, value: str) -> str:
        return value.strip()


class PinnedRoomSchema(BaseModel):
    room: str = Field(min_length=1, max_length=100)
    pinned: bool


class GoldSignalSchema(BaseModel):
    """Tín hiệu do ứng dụng giá vàng đẩy sang qua bot (MVP tích hợp)."""

    type: str
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=2000)
    room: str = GOLD_SIGNALS_ROOM
    source: str = "gold-app"

    @field_validator("type")
    @classmethod
    def validate_signal_type(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in GOLD_SIGNAL_TYPES:
            raise ValueError("Loại tín hiệu không được hỗ trợ.")
        return value

    @field_validator("title", "body")
    @classmethod
    def strip_signal_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Nội dung tín hiệu không được để trống.")
        return value



class PollCreateSchema(BaseModel):
    """Bình chọn trong phòng chat (ví dụ: dự đoán giá vàng tăng/giảm)."""

    question: str = Field(min_length=1, max_length=200)
    options: list[str] = Field(min_length=2, max_length=6)

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Câu hỏi bình chọn không được để trống.")
        return value

    @field_validator("options")
    @classmethod
    def normalize_options(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if any(not value or len(value) > 80 for value in cleaned):
            raise ValueError("Mỗi lựa chọn phải có từ 1 đến 80 ký tự.")
        if len({value.casefold() for value in cleaned}) != len(cleaned):
            raise ValueError("Các lựa chọn bình chọn không được trùng nhau.")
        return cleaned


class PollVoteSchema(BaseModel):
    option_id: str = Field(min_length=1, max_length=20)


class ForwardMessageSchema(BaseModel):
    message_id: str = Field(min_length=1, max_length=64)
    target_room: str = Field(min_length=1, max_length=100)


PERSPECTIVE_ROLES = (
    ("Người trong cuộc", "Hãy suy nghĩ như người đang trực tiếp đối mặt tình huống."),
    ("Gia đình", "Hãy nhìn vấn đề từ góc độ gia đình và những người thân."),
    ("Tài chính", "Hãy cân nhắc thu nhập, chi phí và sự ổn định tài chính."),
    ("Rủi ro bị bỏ sót", "Hãy tìm những rủi ro hoặc hệ quả mà mọi người chưa nhận thấy."),
    ("Học tập & mục tiêu", "Hãy đặt việc học và mục tiêu cá nhân ở góc nhìn trung tâm."),
    ("Cơ hội dài hạn", "Hãy cân nhắc cơ hội và ảnh hưởng trong dài hạn."),
    ("Người bạn thân", "Hãy nhìn vấn đề như một người bạn thân muốn lắng nghe và hỗ trợ."),
)


COMMON_WORDS = {
    "những", "trong", "được", "không", "người", "mình", "chúng", "với", "của",
    "một", "các", "đang", "này", "đó", "thì", "là", "và", "hay", "nếu", "khi",
    "cần", "nên", "phải", "sẽ", "có", "cho", "để", "về", "đến", "từ", "theo",
    "việc", "hơn", "cũng", "rằng", "vì", "tôi", "em", "anh", "chị", "bạn",
}
MESSAGE_REACTIONS = {"👍", "❤️", "😂", "😮", "😢", "🙏"}
MESSAGE_RATE_LIMIT = 8
MESSAGE_RATE_WINDOW_SECONDS = 10
message_rate_events: dict[tuple[str, str], list[float]] = {}
message_rate_lock = asyncio.Lock()


def chat_room_state_id(username: str, room: str) -> str:
    return hashlib.sha256(f"{username}\0{room}".encode("utf-8")).hexdigest()


async def available_chat_rooms(username: str, pinned_rooms: list[str]) -> list[str]:
    try:
        users = await user_collection.find(
            {"username": {"$ne": username}}, {"username": 1, "_id": 0}
        ).to_list(length=5000)
        groups = await database["groups"].find(
            {"members": username}, {"_id": 1}
        ).to_list(length=500)
        active_rooms = await message_collection.distinct(
            "room", {"sender": {"$ne": username}}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải trạng thái cuộc trò chuyện.") from exc
    private_rooms = {
        private_room_id(username, user["username"])
        for user in users
    }
    group_rooms = {group["_id"] for group in groups}
    known_rooms = private_rooms | group_rooms | {GOLD_SIGNALS_ROOM}
    return list(
        (set(active_rooms) & known_rooms)
        | (set(pinned_rooms) & known_rooms)
    )


async def allow_chat_message(room: str, username: str) -> bool:
    now = time.monotonic()
    key = (room, username)
    async with message_rate_lock:
        recent = [
            timestamp
            for timestamp in message_rate_events.get(key, [])
            if now - timestamp < MESSAGE_RATE_WINDOW_SECONDS
        ]
        if len(recent) >= MESSAGE_RATE_LIMIT:
            message_rate_events[key] = recent
            return False
        recent.append(now)
        message_rate_events[key] = recent
        if len(message_rate_events) > 5000:
            for stale_key in [
                event_key for event_key, events in message_rate_events.items()
                if not events or now - events[-1] >= MESSAGE_RATE_WINDOW_SECONDS
            ]:
                message_rate_events.pop(stale_key, None)
    return True


def build_message_reaction_summary(reactions: dict) -> list[dict[str, object]]:
    grouped: dict[str, list[str]] = {}
    for reaction in reactions.values():
        emoji = reaction.get("emoji")
        username = reaction.get("username")
        if emoji in MESSAGE_REACTIONS and isinstance(username, str):
            grouped.setdefault(emoji, []).append(username)
    return [
        {"emoji": emoji, "count": len(usernames), "users": sorted(usernames)}
        for emoji, usernames in sorted(grouped.items())
    ]


MENTION_PATTERN = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9_.-]{3,30})")


def extract_mentions(content: str) -> list[str]:
    """Lấy danh sách @username được nhắc trong tin nhắn (không trùng, giữ thứ tự)."""
    mentions: list[str] = []
    for match in MENTION_PATTERN.finditer(content or ""):
        username = match.group(1).rstrip(".-")
        if len(username) >= 3 and username not in mentions:
            mentions.append(username)
    return mentions[:20]


def present_poll(poll: dict | None) -> dict | None:
    """Chuẩn hóa dữ liệu bình chọn để gửi cho frontend kèm tổng phiếu."""
    if not isinstance(poll, dict):
        return None
    raw_votes = poll.get("votes") if isinstance(poll.get("votes"), dict) else {}
    # Phiếu lưu theo khóa băm (username có thể chứa dấu chấm) giống reactions.
    votes = {
        vote["username"]: vote["option_id"]
        for vote in raw_votes.values()
        if isinstance(vote, dict) and vote.get("username") and vote.get("option_id")
    }
    options = []
    for option in poll.get("options", []):
        if not isinstance(option, dict) or not option.get("id"):
            continue
        voters = sorted(user for user, choice in votes.items() if choice == option["id"])
        options.append({
            "id": option["id"],
            "text": option.get("text", ""),
            "votes": len(voters),
            "voters": voters,
        })
    return {
        "question": poll.get("question", ""),
        "options": options,
        "votes": votes,
        "total_votes": sum(option["votes"] for option in options),
        "closed": bool(poll.get("closed")),
        "created_by": poll.get("created_by", ""),
    }


def present_message(message: dict) -> dict:
    """Chuẩn hóa một tin nhắn trước khi trả qua API/WebSocket."""
    if isinstance(message.get("_id"), ObjectId):
        message["_id"] = str(message["_id"])
    if isinstance(message.get("created_at"), datetime.datetime):
        message["created_at"] = message["created_at"].isoformat()
    reactions = message.get("reactions", {})
    message["reactions"] = (
        build_message_reaction_summary(reactions) if isinstance(reactions, dict) else reactions
    )
    message["is_pinned"] = bool(message.get("is_pinned"))
    if message.get("poll"):
        message["poll"] = present_poll(message["poll"])
    return message


def assign_perspective_roles(members: list[str]) -> dict[str, dict[str, str]]:
    roles = list(PERSPECTIVE_ROLES)
    secrets.SystemRandom().shuffle(roles)
    assignments = {}
    for index, member in enumerate(members):
        role_name, prompt = roles[index % len(roles)]
        if index >= len(roles):
            role_name = f"{role_name} ({index // len(roles) + 1})"
        assignments[member] = {"name": role_name, "prompt": prompt}
    return assignments


def perspective_response_key(username: str) -> str:
    return hashlib.sha256(username.encode("utf-8")).hexdigest()


def build_perspective_map(
    responses: dict[str, dict[str, str]],
    roles: dict[str, dict[str, str]],
) -> dict:
    directions: dict[str, dict] = {}
    word_counts: dict[str, int] = {}
    for username, response in responses.items():
        direction = response.get("direction", "").strip()
        if direction:
            normalized = direction.casefold()
            direction_group = directions.setdefault(normalized, {"label": direction, "roles": []})
            direction_group["roles"].append(roles[username]["name"])
        answer_words = {
            word.casefold()
            for word in re.findall(r"[^\W_]+", response.get("answer", ""), flags=re.UNICODE)
            if len(word) > 2 and word.casefold() not in COMMON_WORDS
        }
        for word in answer_words:
            word_counts[word] = word_counts.get(word, 0) + 1

    return {
        "common_words": [
            {"word": word, "count": count}
            for word, count in sorted(
                word_counts.items(), key=lambda item: (-item[1], item[0])
            )
            if count > 1
        ][:8],
        "directions": list(directions.values()),
    }


async def require_perspective_group(group_id: str, username: str) -> dict:
    try:
        group = await database["groups"].find_one(
            {"_id": group_id, "members": username}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xác thực thành viên nhóm.") from exc
    if not group:
        raise HTTPException(status_code=404, detail="Không tìm thấy nhóm hoặc bạn không thuộc nhóm này.")
    return group


def present_perspective_topic(topic: dict, username: str) -> dict:
    responses = topic.get("responses", {})
    response_key = perspective_response_key(username)
    revealed = topic.get("status") == "revealed"
    result = {
        "id": topic["_id"],
        "title": topic["title"],
        "situation": topic["situation"],
        "creator": topic["creator"],
        "status": topic["status"],
        "member_count": len(topic["members"]),
        "submitted_count": len(responses),
        "own_role": topic["roles"].get(username),
        "own_submitted": response_key in responses,
        "created_at": topic["created_at"].isoformat(),
    }
    if revealed:
        perspectives = [
            {
                "username": member,
                "role": topic["roles"][member]["name"],
                **responses[perspective_response_key(member)],
            }
            for member in topic["members"]
            if perspective_response_key(member) in responses
        ]
        perspectives.sort(key=lambda perspective: perspective["role"])
        result["initial_thought"] = topic["initial_thought"]
        result["perspectives"] = perspectives
        visible_responses = {
            member: responses[perspective_response_key(member)]
            for member in topic["members"]
            if perspective_response_key(member) in responses
        }
        result["map"] = build_perspective_map(visible_responses, topic["roles"])
    elif username == topic["creator"]:
        result["initial_thought"] = topic["initial_thought"]
    if not revealed and response_key in responses:
        result["own_response"] = responses[response_key]
    return result


WORLD_STAGES = (
    (0, "Bến gặp gỡ", "Một thế giới nhỏ bắt đầu từ cuộc trò chuyện của hai bạn.", "🏝️"),
    (10, "Con đường chung", "Mỗi lần ghé thăm lại mở thêm một lối đi.", "🛤️"),
    (30, "Quán quen", "Hai bạn đã có một góc thân thuộc của riêng mình.", "☕"),
    (75, "Vườn kỷ niệm", "Những kỷ niệm được lưu lại đang làm khu vườn lớn lên.", "🌳"),
    (150, "Thành phố đôi", "Một thế giới đầy dấu ấn chung đã thành hình.", "🏙️"),
)


def build_world_progress(message_count: int, memory_count: int, game_count: int) -> dict:
    score = message_count + memory_count * 10 + game_count * 15
    stage_index = max(
        index for index, (threshold, _, _, _) in enumerate(WORLD_STAGES)
        if score >= threshold
    )
    threshold, name, description, landmark = WORLD_STAGES[stage_index]
    next_threshold = (
        WORLD_STAGES[stage_index + 1][0]
        if stage_index + 1 < len(WORLD_STAGES)
        else None
    )
    progress = 100 if next_threshold is None else round(
        (score - threshold) / (next_threshold - threshold) * 100
    )
    return {
        "level": stage_index + 1,
        "name": name,
        "description": description,
        "landmark": landmark,
        "score": score,
        "next_threshold": next_threshold,
        "progress": progress,
    }


PET_SPECIES = {
    "cat": {"emoji": "🐱", "label": "Mèo"},
    "dog": {"emoji": "🐶", "label": "Cún"},
    "rabbit": {"emoji": "🐰", "label": "Thỏ"},
    "dragon": {"emoji": "🐲", "label": "Rồng"},
    "capybara": {"emoji": "🐹", "label": "Capybara"},
}
PET_ACTIONS = {
    "feed": {
        "experience": 5,
        "affection": 0,
        "message": "vừa được cho ăn ngon",
        "needs": {"hunger": 45, "happiness": 5},
    },
    "play": {
        "experience": 8,
        "affection": 1,
        "message": "đang vui vẻ chơi đùa",
        "needs": {"hunger": -5, "energy": -16, "happiness": 25, "cleanliness": -6},
    },
    "pet": {
        "experience": 3,
        "affection": 1,
        "message": "được vuốt ve âu yếm",
        "needs": {"happiness": 12, "energy": 4},
    },
    "groom": {
        "experience": 5,
        "affection": 1,
        "message": "vừa được chải chuốt",
        "needs": {"cleanliness": 35, "happiness": 4},
    },
}
PET_ACTION_COOLDOWN_SECONDS = 5
PET_NEED_DEFAULTS = {
    "hunger": 85.0,
    "energy": 80.0,
    "happiness": 75.0,
    "cleanliness": 90.0,
}


def advance_shared_pet(
    pet: dict,
    now: datetime.datetime,
    timezone_offset_minutes: int | None = None,
) -> dict:
    updated = dict(pet)
    timezone_offset_minutes = pet.get(
        "timezone_offset_minutes",
        timezone_offset_minutes if timezone_offset_minutes is not None else 0,
    )
    updated["timezone_offset_minutes"] = timezone_offset_minutes
    last_updated = pet.get("last_updated") or pet.get("created_at") or now
    if last_updated.tzinfo is None:
        last_updated = last_updated.replace(tzinfo=datetime.timezone.utc)
    elapsed_seconds = max(0, (now - last_updated).total_seconds())
    needs = {
        key: float(pet.get(key, value))
        for key, value in PET_NEED_DEFAULTS.items()
    }

    if elapsed_seconds > 30 * 24 * 60 * 60:
        local_now = now - datetime.timedelta(minutes=timezone_offset_minutes)
        needs.update({
            "hunger": 10.0,
            "energy": 85.0 if local_now.hour >= 22 or local_now.hour < 7 else 55.0,
            "happiness": 25.0,
            "cleanliness": 35.0,
        })
    else:
        cursor = last_updated
        while cursor < now:
            step_end = min(now, cursor + datetime.timedelta(minutes=15))
            hours = (step_end - cursor).total_seconds() / 3600
            midpoint = cursor + (step_end - cursor) / 2 - datetime.timedelta(
                minutes=timezone_offset_minutes
            )
            sleeping = midpoint.hour >= 22 or midpoint.hour < 7
            needs["hunger"] = max(10, needs["hunger"] - 0.9 * hours)
            needs["cleanliness"] = max(35, needs["cleanliness"] - 0.22 * hours)
            if sleeping:
                needs["energy"] = min(100, needs["energy"] + 4 * hours)
            else:
                needs["energy"] = max(20, needs["energy"] - 1.6 * hours)
                needs["happiness"] = max(25, needs["happiness"] - 0.45 * hours)
            cursor = step_end

    updated.update({key: round(value, 1) for key, value in needs.items()})
    updated["last_updated"] = now
    local_now = now - datetime.timedelta(minutes=timezone_offset_minutes)
    updated["sleeping"] = (
        local_now.hour >= 22 or local_now.hour < 7 or needs["energy"] <= 22
    )
    if updated["sleeping"]:
        updated["mood"] = "đang ngủ ngon, bé không cần được đánh thức đâu"
    elif needs["hunger"] < 30:
        updated["mood"] = "hơi đói rồi, nhưng vẫn ổn và đang chờ bữa ăn"
    elif needs["energy"] < 35:
        updated["mood"] = "đang thư giãn để lấy lại năng lượng"
    elif needs["cleanliness"] < 45:
        updated["mood"] = "muốn được chải chuốt một chút"
    elif needs["happiness"] < 40:
        updated["mood"] = "đang tò mò chờ hai bạn chơi cùng"
    else:
        updated["mood"] = "khỏe khoắn, tò mò và sẵn sàng chơi"
    updated["activity"] = (
        "sleeping" if updated["sleeping"] else
        "playful" if needs["happiness"] >= 75 and needs["energy"] >= 45 else
        "resting" if needs["energy"] < 45 else
        "curious"
    )
    return updated


def apply_shared_pet_action(
    pet: dict,
    action_name: str,
    now: datetime.datetime,
    timezone_offset_minutes: int,
) -> dict:
    updated = advance_shared_pet(pet, now, timezone_offset_minutes)
    for need, change in PET_ACTIONS[action_name]["needs"].items():
        updated[need] = round(max(0, min(100, updated[need] + change)), 1)
    updated["last_action"] = action_name
    updated["last_action_at"] = now
    updated["last_updated"] = now
    return advance_shared_pet(updated, now, timezone_offset_minutes)


def present_shared_pet(
    pet: dict | None,
    now: datetime.datetime | None = None,
    timezone_offset_minutes: int | None = None,
) -> dict | None:
    if not pet:
        return None
    pet = advance_shared_pet(
        pet,
        now or datetime.datetime.now(datetime.timezone.utc),
        timezone_offset_minutes,
    )
    species = PET_SPECIES[pet["species"]]
    experience = pet.get("experience", 0)
    return {
        "name": pet["name"],
        "species": pet["species"],
        "species_label": species["label"],
        "emoji": species["emoji"],
        "level": min(10, experience // 50 + 1),
        "experience": experience,
        "experience_in_level": experience % 50 if experience < 450 else 50,
        "affection": pet.get("affection", 0),
        "interactions": pet.get("interactions", 0),
        "last_action": pet.get("last_action", ""),
        "needs": {
            "hunger": pet["hunger"],
            "energy": pet["energy"],
            "happiness": pet["happiness"],
            "cleanliness": pet["cleanliness"],
        },
        "mood": pet["mood"],
        "activity": pet["activity"],
        "sleeping": pet["sleeping"],
        "as_of": pet["last_updated"].isoformat(),
        "created_by": pet["created_by"],
        "created_at": pet["created_at"].isoformat(),
    }


async def get_current_username(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    if not credentials:
        raise HTTPException(status_code=401, detail="Vui lòng đăng nhập.")
    username = decode_access_token(credentials.credentials)
    try:
        if not await user_collection.find_one({"username": username}, {"_id": 1}):
            raise HTTPException(status_code=401, detail="Tài khoản không còn tồn tại.")
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể kết nối cơ sở dữ liệu.") from exc
    return username


async def require_admin(username: Annotated[str, Depends(get_current_username)]) -> str:
    if not ADMIN_USERNAME or not ADMIN_PASSWORD:
        raise HTTPException(status_code=503, detail="Admin chưa được cấu hình trên máy chủ.")
    if not hmac.compare_digest(username, ADMIN_USERNAME):
        raise HTTPException(status_code=403, detail="Bạn không có quyền quản trị.")
    return username


def private_room_id(username_a: str, username_b: str) -> str:
    first, second = sorted((username_a, username_b))
    return f"chat_{first}_{second}"


async def is_room_member(room: str, username: str) -> bool:
    if room == f"inbox_{username}":
        # Kênh riêng luôn mở sau đăng nhập để nhận lời mời gọi khi người
        # dùng chưa mở cuộc trò chuyện nào; chỉ chính chủ vào được.
        return True
    if room == GOLD_SIGNALS_ROOM:
        # Phòng tín hiệu giá vàng là phòng công khai: mọi tài khoản đã đăng ký
        # đều vào được (endpoint WebSocket còn kiểm tra tài khoản tồn tại).
        return True
    if room.startswith("group_"):
        try:
            return await database["groups"].find_one(
                {"_id": room, "members": username}, {"_id": 1}
            ) is not None
        except PyMongoError as exc:
            raise HTTPException(status_code=503, detail="Không thể xác thực thành viên nhóm.") from exc
    try:
        users = await user_collection.find(
            {"username": {"$ne": username}}, {"username": 1, "_id": 0}
        ).to_list(length=5000)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể kết nối cơ sở dữ liệu.") from exc
    return any(private_room_id(username, user["username"]) == room for user in users)


@app.get("/api/config")
async def public_config():
    """Cấu hình công khai cho frontend (không chứa secret).

    GOLD_DASHBOARD_URL: địa chỉ public của dashboard giá vàng khi triển
    khai lên máy chủ (vd https://gold-community-gold.onrender.com).
    Để trống khi chạy local — frontend tự suy hostname:8501 như cũ.
    """
    return {"gold_dashboard_url": os.getenv("GOLD_DASHBOARD_URL", "").strip()}


@app.get("/api/health")
async def health():
    try:
        await user_collection.database.command("ping")
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể kết nối cơ sở dữ liệu.") from exc
    return {"status": "ok"}


def fetch_youtube_search_results(query: str) -> list[dict[str, str]]:
    params = urllib.parse.urlencode({
        "key": YOUTUBE_API_KEY,
        "part": "snippet",
        "type": "video",
        "maxResults": 10,
        "safeSearch": "moderate",
        "q": query,
    })
    request = urllib.request.Request(
        f"https://www.googleapis.com/youtube/v3/search?{params}",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        logger.warning("YouTube search API returned HTTP %s.", exc.code)
        raise HTTPException(status_code=502, detail="YouTube hiện không thể tìm kiếm video.") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        logger.warning("YouTube search request failed (%s).", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Không thể kết nối dịch vụ tìm kiếm YouTube.") from exc

    results = []
    if not isinstance(payload, dict) or not isinstance(payload.get("items", []), list):
        raise HTTPException(status_code=502, detail="YouTube trả về kết quả tìm kiếm không hợp lệ.")
    for item in payload.get("items", []):
        if not isinstance(item, dict):
            continue
        item_id = item.get("id", {})
        snippet = item.get("snippet", {})
        if not isinstance(item_id, dict) or not isinstance(snippet, dict):
            continue
        video_id = item_id.get("videoId", "")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            continue
        thumbnails = snippet.get("thumbnails", {})
        thumbnail = ""
        if isinstance(thumbnails, dict):
            for name in ("medium", "default", "high"):
                image = thumbnails.get(name)
                image_url = image.get("url") if isinstance(image, dict) else ""
                if isinstance(image_url, str) and image_url.startswith("https://i.ytimg.com/"):
                    thumbnail = image_url
                    break
        results.append({
            "video_id": video_id,
            "title": str(snippet.get("title", "YouTube video"))[:200],
            "channel": str(snippet.get("channelTitle", ""))[:100],
            "thumbnail_url": thumbnail,
        })
    return results


@app.get("/api/youtube/search")
async def search_youtube_videos(
    query: Annotated[str, Query(min_length=2, max_length=100)],
    _: Annotated[str, Depends(get_current_username)],
):
    if not YOUTUBE_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Tìm kiếm YouTube chưa được bật. Hãy cấu hình YOUTUBE_API_KEY trên máy chủ.",
        )
    query = query.strip()
    if len(query) < 2:
        raise HTTPException(status_code=422, detail="Nhập ít nhất 2 ký tự để tìm kiếm.")
    return {"items": await asyncio.to_thread(fetch_youtube_search_results, query)}


@app.post("/api/register")
async def register(data: RegisterSchema):
    if ADMIN_USERNAME and hmac.compare_digest(data.username, ADMIN_USERNAME):
        raise HTTPException(status_code=409, detail="Tài khoản quản trị được tạo từ cấu hình máy chủ.")
    if hmac.compare_digest(data.username, GOLD_BOT_USERNAME):
        raise HTTPException(status_code=409, detail="Tài khoản bot hệ thống không thể đăng ký.")
    try:
        if await user_collection.find_one({"phone": data.phone}, {"_id": 1}):
            raise HTTPException(status_code=409, detail="Số điện thoại đã được đăng ký.")
        await user_collection.insert_one({
            "username": data.username,
            "password": hash_password(data.password),
            "phone": data.phone,
            "created_at": datetime.datetime.now(datetime.timezone.utc),
            "bio": "",
            "avatar_url": "",
        })
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Tên tài khoản hoặc số điện thoại đã được đăng ký.") from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể lưu tài khoản.") from exc
    return {"status": "ok", "message": "Đăng ký thành công!"}


@app.post("/api/login")
async def login(data: AuthSchema):
    if await login_is_rate_limited(data.username):
        raise HTTPException(
            status_code=429,
            detail="Bạn đã đăng nhập sai quá nhiều lần. Vui lòng chờ 1 phút rồi thử lại.",
        )
    try:
        user = await user_collection.find_one({"username": data.username})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể kết nối cơ sở dữ liệu.") from exc
    if not user or not verify_password(data.password, user.get("password", "")):
        await record_login_failure(data.username)
        raise HTTPException(status_code=401, detail="Sai tài khoản hoặc mật khẩu.")
    await clear_login_failures(data.username)
    return {
        "status": "ok",
        "username": data.username,
        "is_admin": bool(ADMIN_USERNAME and hmac.compare_digest(data.username, ADMIN_USERNAME)),
        "access_token": create_access_token(data.username),
        "refresh_token": create_refresh_token(data.username),
        "token_type": "bearer",
    }


@app.post("/api/auth/refresh")
async def refresh_access_token(data: RefreshTokenSchema):
    username = decode_refresh_token(data.refresh_token)
    try:
        if not await user_collection.find_one({"username": username}, {"_id": 1}):
            raise HTTPException(status_code=401, detail="Tài khoản không còn tồn tại.")
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể kết nối cơ sở dữ liệu.") from exc
    return {
        "status": "ok",
        "username": username,
        "access_token": create_access_token(username),
        "refresh_token": create_refresh_token(username),
        "token_type": "bearer",
    }


@app.get("/api/me")
async def get_me(username: Annotated[str, Depends(get_current_username)]):
    return {
        "username": username,
        "is_admin": bool(ADMIN_USERNAME and hmac.compare_digest(username, ADMIN_USERNAME)),
    }


@app.get("/api/users")
async def get_all_users(_: Annotated[str, Depends(get_current_username)]):
    try:
        # Ẩn tài khoản bot hệ thống khỏi danh sách người dùng có thể trò chuyện.
        cursor = user_collection.find(
            {"username": {"$ne": GOLD_BOT_USERNAME}}, {"username": 1, "_id": 0}
        ).sort("username", 1)
        users = await cursor.to_list(length=5000)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải danh sách tài khoản.") from exc
    return [user["username"] for user in users]


def fetch_gold_ticker() -> dict:
    """Lấy giá vàng GC=F mới nhất từ Yahoo Chart API (đồng bộ, chạy trong threadpool).

    Trả payload thành công; lỗi mạng/parse thì ném ngoại lệ để endpoint
    chuyển thành {"available": False} — không bao giờ bịa số.
    Tách riêng hàm này để test mock được.
    """
    params = urllib.parse.urlencode({"range": "1d", "interval": "1m"})
    request = urllib.request.Request(
        f"https://query1.finance.yahoo.com/v8/finance/chart/GC=F?{params}",
        headers={
            "Accept": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
        },
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        payload = json.load(response)

    try:
        meta = payload["chart"]["result"][0]["meta"]
        price = meta["regularMarketPrice"]
        previous_close = meta["chartPreviousClose"]
        quote_epoch = meta["regularMarketTime"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Yahoo Chart API trả về dữ liệu giá vàng không hợp lệ.") from exc

    numbers = (price, previous_close, quote_epoch)
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in numbers):
        raise ValueError("Yahoo Chart API trả về dữ liệu giá vàng không hợp lệ.")
    if not all(math.isfinite(value) for value in numbers) or price <= 0 or previous_close <= 0:
        raise ValueError("Yahoo Chart API trả về dữ liệu giá vàng không hợp lệ.")

    change = price - previous_close
    quote_time = DateTime.fromtimestamp(quote_epoch, tz=timezone.utc).astimezone(VN_TIMEZONE)
    return {
        "available": True,
        "price": round(float(price), 2),
        "change": round(float(change), 2),
        "change_pct": round(float(change) / float(previous_close) * 100, 4),
        "quote_time": quote_time.isoformat(),
        "source": GOLD_TICKER_SOURCE,
    }


async def get_gold_ticker_payload() -> dict:
    """Giá vàng GC=F có cache 30s, dùng chung cho ticker và bot tự động.

    Lỗi nguồn giá trả {"available": False} êm, không bao giờ bịa số.
    """
    now = time.monotonic()
    cached = _gold_ticker_cache.get("payload")
    if cached is not None and now - _gold_ticker_cache.get("fetched_at", 0.0) < GOLD_TICKER_CACHE_SECONDS:
        return dict(cached)
    try:
        payload = await asyncio.to_thread(fetch_gold_ticker)
    except Exception as exc:  # lỗi mạng/parse: hiện "chưa có dữ liệu", không sập API
        logger.warning("Không lấy được giá vàng cho ticker (%s).", type(exc).__name__)
        payload = {"available": False, "source": GOLD_TICKER_SOURCE}
    _gold_ticker_cache["fetched_at"] = time.monotonic()
    _gold_ticker_cache["payload"] = payload
    return dict(payload)


@app.get("/api/gold/ticker")
async def get_gold_ticker(_: Annotated[str, Depends(get_current_username)]):
    """Giá vàng cho thanh ticker của Chat; lỗi nguồn giá vẫn trả HTTP 200 êm."""
    return await get_gold_ticker_payload()


async def ensure_gold_bot_account() -> None:
    """Tạo tài khoản bot hệ thống + phòng tín hiệu mặc định nếu chưa có.

    Bot không đăng nhập bằng mật khẩu (mật khẩu ngẫu nhiên, không lưu ở đâu);
    nó chỉ đăng tin qua POST /api/bot/gold-signal với BOT_SECRET. Phòng
    "gold-signals" là phòng công khai theo mã phòng (xem is_room_member),
    document trong collection groups chỉ giữ metadata hiển thị của phòng.
    """
    try:
        bot = await user_collection.find_one({"username": GOLD_BOT_USERNAME}, {"_id": 1})
        if not bot:
            try:
                await user_collection.insert_one({
                    "username": GOLD_BOT_USERNAME,
                    "password": hash_password(secrets.token_urlsafe(32)),
                    "created_at": datetime.datetime.now(datetime.timezone.utc),
                    "bio": "Bot tự động đăng giá, dự báo và cảnh báo từ ứng dụng Phân tích giá vàng.",
                    "avatar_url": "",
                    "is_bot": True,
                    "display_name": GOLD_BOT_DISPLAY_NAME,
                })
            except DuplicateKeyError:
                pass
        await database["groups"].update_one(
            {"_id": GOLD_SIGNALS_ROOM},
            {
                "$setOnInsert": {
                    "name": "Tín hiệu giá vàng",
                    "created_by": GOLD_BOT_USERNAME,
                    "members": [],
                    "public": True,
                    "created_at": datetime.datetime.now(datetime.timezone.utc),
                }
            },
            upsert=True,
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể khởi tạo bot giá vàng.") from exc


async def post_gold_bot_message(
    title: str,
    body: str,
    signal_type: str = "alert",
    source: str = "gold-bot",
    poll: dict | None = None,
    content: str | None = None,
) -> dict:
    """Đăng một tin của Bot Giá Vàng vào gold-signals và phát realtime.

    Ngoài broadcast trong phòng, còn phát sự kiện nhẹ "gold_signal_alert"
    tới mọi kết nối đang online ở phòng khác để frontend hiện toast.
    """
    await ensure_gold_bot_account()
    now = datetime.datetime.now(datetime.timezone.utc)
    message = {
        "type": "chat",
        "room": GOLD_SIGNALS_ROOM,
        "sender": GOLD_BOT_USERNAME,
        "content": content if content is not None else body,
        "title": title,
        "signal_type": signal_type,
        "source": source,
        "is_bot": True,
        "timestamp": now.astimezone(VN_TIMEZONE).strftime("%H:%M"),
        "created_at": now,
        "is_edited": False,
        "is_deleted": False,
        "is_pinned": False,
        "delivered_to": [],
        "read_by": {},
        "reactions": {},
    }
    if poll is not None:
        message["poll"] = poll
    try:
        result = await message_collection.insert_one(message)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể lưu tín hiệu giá vàng.") from exc
    message["_id"] = result.inserted_id
    present_message(message)
    await manager.broadcast_to_room(GOLD_SIGNALS_ROOM, message)
    broadcast_to_all = getattr(manager, "broadcast_to_all", None)
    if broadcast_to_all is not None:
        await broadcast_to_all({
            "type": "gold_signal_alert",
            "room": GOLD_SIGNALS_ROOM,
            "title": title,
            "message_id": message["_id"],
        })
    return message


async def _claim_gold_bot_event(event_id: str, doc: dict | None = None) -> bool:
    """Giành quyền đăng một sự kiện bot đúng một lần (chống trùng khi restart).

    _id duy nhất theo sự kiện/ngày nên insert trùng khóa = đã có người đăng.
    """
    try:
        await gold_bot_state_collection.insert_one({
            "_id": event_id,
            "created_at": datetime.datetime.now(datetime.timezone.utc),
            **(doc or {}),
        })
        return True
    except DuplicateKeyError:
        return False


async def _release_gold_bot_event(event_id: str) -> None:
    with suppress(PyMongoError):
        await gold_bot_state_collection.delete_one({"_id": event_id})


def _format_gold_price(ticker: dict) -> str:
    return f"${ticker['price']:,.2f}/oz"


def _format_gold_change(ticker: dict) -> str:
    return f"{ticker['change']:+,.2f} USD ({ticker['change_pct']:+.2f}%)"


def _gold_quote_clock(ticker: dict) -> str:
    try:
        quote_time = DateTime.fromisoformat(str(ticker.get("quote_time", "")))
    except ValueError:
        return ""
    return quote_time.astimezone(VN_TIMEZONE).strftime("%H:%M %d/%m/%Y")


def gold_alert_level(change_pct: float) -> int:
    """Ngưỡng nguyên % đã chạm: 1.0–1.99% → 1, 2.0–2.99% → 2, ..."""
    if not isinstance(change_pct, (int, float)) or not math.isfinite(change_pct):
        return 0
    return int(abs(change_pct))


async def check_gold_price_alert(ticker: dict, now_vn: DateTime | None = None) -> bool:
    """Cảnh báo khi |thay đổi %| chạm ngưỡng nguyên mới trong ngày.

    Mỗi ngưỡng mỗi chiều chỉ báo một lần/ngày (claim trong MongoDB).
    Giá nhảy vọt qua nhiều ngưỡng giữa hai lần kiểm tra thì chỉ đăng một
    tin cho ngưỡng cao nhất và đánh dấu các ngưỡng thấp hơn đã báo.
    """
    if not ticker.get("available"):
        return False
    change_pct = float(ticker["change_pct"])
    level = gold_alert_level(change_pct)
    if level < 1:
        return False
    now_vn = now_vn or DateTime.now(VN_TIMEZONE)
    direction = "up" if change_pct > 0 else "down"
    date_key = now_vn.date().isoformat()
    claimed_highest = False
    for threshold in range(1, level + 1):
        claimed = await _claim_gold_bot_event(
            f"alert:{date_key}:{direction}:{threshold}",
            {"kind": "price_alert", "date": date_key, "direction": direction,
             "threshold": threshold},
        )
        if threshold == level:
            claimed_highest = claimed
    if not claimed_highest:
        return False
    direction_text = "tăng" if direction == "up" else "giảm"
    arrow = "▲" if direction == "up" else "▼"
    title = f"{arrow} Vàng {direction_text} {level}% trong phiên"
    quote_clock = _gold_quote_clock(ticker)
    body = (
        f"Giá GC=F {_format_gold_price(ticker)}, {_format_gold_change(ticker)} "
        f"so với đóng cửa phiên trước"
        + (f", báo giá lúc {quote_clock} (giờ VN)" if quote_clock else "")
        + ". Nguồn: Yahoo Chart API (có thể trễ ~10 phút so với sàn). "
        "Thông tin tham khảo, không phải lời khuyên đầu tư."
    )
    try:
        await post_gold_bot_message(title, body, signal_type="alert", source="gold-bot-auto")
    except Exception:
        await _release_gold_bot_event(f"alert:{date_key}:{direction}:{level}")
        raise
    return True


def parse_morning_brief_time(value: str) -> datetime_time:
    try:
        hour, minute = value.strip().split(":", 1)
        return datetime_time(hour=int(hour), minute=int(minute))
    except (ValueError, AttributeError):
        logger.warning("GOLD_BOT_MORNING_BRIEF_TIME không hợp lệ (%r), dùng 08:00.", value)
        return datetime_time(hour=8, minute=0)


def gold_direction_from_change_pct(change_pct: float) -> str:
    """Quy tắc chốt sổ: > +0,1% là tăng, < -0,1% là giảm, còn lại đi ngang."""
    if change_pct > GOLD_DIRECTION_THRESHOLD_PCT:
        return "up"
    if change_pct < -GOLD_DIRECTION_THRESHOLD_PCT:
        return "down"
    return "flat"


async def get_gold_leaderboard(limit: int = 20) -> list[dict]:
    cursor = (
        gold_prediction_score_collection.find({})
        .sort([("points", -1), ("correct", -1), ("username", 1)])
        .limit(limit)
    )
    rows = await cursor.to_list(length=limit)
    leaderboard = []
    for index, row in enumerate(rows, start=1):
        total = int(row.get("total", 0))
        correct = int(row.get("correct", 0))
        leaderboard.append({
            "rank": index,
            "username": row.get("username", ""),
            "points": int(row.get("points", 0)),
            "correct": correct,
            "total": total,
            "accuracy_pct": round(correct / total * 100, 1) if total else 0.0,
        })
    return leaderboard


@app.get("/api/gold/leaderboard")
async def gold_leaderboard(_: Annotated[str, Depends(get_current_username)]):
    """Bảng xếp hạng trò chơi dự đoán giá vàng hằng ngày (top 20)."""
    try:
        leaderboard = await get_gold_leaderboard(limit=20)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải bảng xếp hạng.") from exc
    return {
        "leaderboard": leaderboard,
        "rules": {
            "points_per_correct": GOLD_PREDICTION_POINTS,
            "direction_threshold_pct": GOLD_DIRECTION_THRESHOLD_PCT,
            "description": (
                "Mỗi sáng bot mở bình chọn dự đoán phiên tới. Khi chốt sổ, "
                "thay đổi trên +0,1% tính là Tăng, dưới -0,1% là Giảm, "
                "còn lại là Đi ngang. Đoán đúng được +10 điểm."
            ),
        },
    }


async def settle_daily_gold_poll(state: dict, ticker: dict, now_vn: DateTime) -> bool:
    """Chốt sổ một bình chọn hằng ngày: đóng poll, cộng điểm, đăng tổng kết."""
    change_pct = float(ticker["change_pct"])
    actual = gold_direction_from_change_pct(change_pct)
    # Giành quyền chốt sổ nguyên tử: chỉ một lần chạy được cộng điểm.
    result = await gold_bot_state_collection.update_one(
        {"_id": state["_id"], "settled": {"$ne": True}},
        {"$set": {
            "settled": True,
            "settled_at": datetime.datetime.now(datetime.timezone.utc),
            "actual_direction": actual,
            "actual_change_pct": change_pct,
        }},
    )
    if not getattr(result, "matched_count", 0):
        return False

    message = None
    message_id = state.get("message_id", "")
    if ObjectId.is_valid(str(message_id)):
        message = await message_collection.find_one({
            "_id": ObjectId(str(message_id)), "room": GOLD_SIGNALS_ROOM,
        })
    option_direction = {
        option_id: direction
        for direction, option_id in (state.get("options") or {}).items()
    }
    votes = []
    if message and isinstance(message.get("poll"), dict):
        raw_votes = message["poll"].get("votes") or {}
        votes = [
            vote for vote in raw_votes.values()
            if isinstance(vote, dict) and vote.get("username") and vote.get("option_id")
        ]
    correct_count = 0
    for vote in votes:
        is_correct = option_direction.get(vote["option_id"]) == actual
        correct_count += int(is_correct)
        await gold_prediction_score_collection.update_one(
            {"_id": vote["username"]},
            {
                "$inc": {
                    "points": GOLD_PREDICTION_POINTS if is_correct else 0,
                    "correct": 1 if is_correct else 0,
                    "total": 1,
                },
                "$set": {
                    "username": vote["username"],
                    "updated_at": datetime.datetime.now(datetime.timezone.utc),
                },
            },
            upsert=True,
        )
    if message:
        await message_collection.update_one(
            {"_id": message["_id"]}, {"$set": {"poll.closed": True}}
        )
        updated = await message_collection.find_one({"_id": message["_id"]})
        presented = present_poll((updated or message).get("poll"))
        await manager.broadcast_to_room(GOLD_SIGNALS_ROOM, {
            "type": "poll_update", "_id": str(message["_id"]), "poll": presented,
        })

    actual_text = dict(GOLD_DAILY_POLL_OPTIONS)[actual]
    leaderboard = await get_gold_leaderboard(limit=3)
    top_text = ""
    if leaderboard:
        medals = ("🥇", "🥈", "🥉")
        top_text = " Top 3 hiện tại: " + " · ".join(
            f"{medals[i]} {row['username']} ({row['points']} điểm)"
            for i, row in enumerate(leaderboard)
        ) + "."
    title = f"🏆 Kết quả dự đoán {state.get('date', '')}: {actual_text}"
    body = (
        f"Phiên vừa chốt: giá GC=F {_format_gold_price(ticker)}, "
        f"{_format_gold_change(ticker)} so với đóng cửa phiên trước — "
        f"tính là {actual_text} (quy tắc: trên +0,1% Tăng, dưới -0,1% Giảm, "
        f"còn lại Đi ngang). {correct_count}/{len(votes)} người đoán đúng, "
        f"mỗi người đúng được +{GOLD_PREDICTION_POINTS} điểm.{top_text} "
        "Bấm nút Bảng xếp hạng ở cột trái để xem toàn bộ thứ hạng."
    )
    await post_gold_bot_message(title, body, signal_type="forecast", source="gold-bot-auto")
    return True


async def settle_pending_daily_gold_polls(ticker: dict, now_vn: DateTime) -> int:
    """Chốt mọi bình chọn hằng ngày của các ngày trước chưa chốt sổ."""
    today = now_vn.date().isoformat()
    cursor = gold_bot_state_collection.find(
        {"kind": "daily_poll", "settled": {"$ne": True}, "date": {"$lt": today}}
    ).sort("date", 1)
    pending = await cursor.to_list(length=30)
    settled = 0
    for state in pending:
        if await settle_daily_gold_poll(state, ticker, now_vn):
            settled += 1
    return settled


async def maybe_post_morning_brief(ticker: dict, now_vn: DateTime | None = None) -> bool:
    """Bản tin sáng + bình chọn dự đoán, đúng một lần mỗi ngày (giờ VN).

    Backend khởi động sau giờ bản tin vẫn đăng bù một lần trong ngày
    (tắt bằng GOLD_BOT_MORNING_CATCHUP=false, khi đó chỉ đăng trong
    10 phút đầu sau giờ hẹn).
    """
    if not ticker.get("available"):
        return False
    now_vn = now_vn or DateTime.now(VN_TIMEZONE)
    brief_time = parse_morning_brief_time(GOLD_BOT_MORNING_BRIEF_TIME)
    if now_vn.time() < brief_time:
        return False
    if not GOLD_BOT_MORNING_CATCHUP:
        brief_moment = DateTime.combine(now_vn.date(), brief_time, tzinfo=VN_TIMEZONE)
        if now_vn >= brief_moment + timedelta(minutes=10):
            return False
    date_key = now_vn.date().isoformat()
    if not await _claim_gold_bot_event(
        f"morning:{date_key}", {"kind": "morning_brief", "date": date_key}
    ):
        return False
    try:
        await settle_pending_daily_gold_polls(ticker, now_vn)
        direction_text = dict(GOLD_DAILY_POLL_OPTIONS)[
            gold_direction_from_change_pct(float(ticker["change_pct"]))
        ]
        title = f"☀️ Bản tin sáng {now_vn.strftime('%d/%m/%Y')}"
        body = (
            f"Chào buổi sáng cả nhà! Giá vàng GC=F hiện {_format_gold_price(ticker)}, "
            f"{_format_gold_change(ticker)} so với đóng cửa phiên trước "
            f"(xu hướng phiên vừa qua: {direction_text}). "
            "Mời mọi người thảo luận và bỏ phiếu dự đoán phiên tới ngay bên dưới — "
            f"đoán đúng được +{GOLD_PREDICTION_POINTS} điểm lên bảng xếp hạng. "
            "Nguồn: Yahoo Chart API (có thể trễ ~10 phút). "
            "Thông tin tham khảo, không phải lời khuyên đầu tư."
        )
        await post_gold_bot_message(title, body, signal_type="price", source="gold-bot-auto")
        poll = {
            "question": GOLD_DAILY_POLL_QUESTION,
            "options": [
                {"id": f"opt{index + 1}", "text": text}
                for index, (_, text) in enumerate(GOLD_DAILY_POLL_OPTIONS)
            ],
            "votes": {},
            "closed": False,
            "created_by": GOLD_BOT_USERNAME,
        }
        poll_message = await post_gold_bot_message(
            f"📊 {GOLD_DAILY_POLL_QUESTION}",
            "Bỏ phiếu dự đoán phiên tới: Tăng, Giảm hay Đi ngang? "
            "Chốt sổ vào bản tin sáng ngày mai.",
            signal_type="forecast",
            source="gold-bot-auto",
            poll=poll,
            content=f"📊 Bình chọn: {GOLD_DAILY_POLL_QUESTION}",
        )
        await _claim_gold_bot_event(f"daily_poll:{date_key}", {
            "kind": "daily_poll",
            "date": date_key,
            "message_id": poll_message["_id"],
            "options": {
                direction: f"opt{index + 1}"
                for index, (direction, _) in enumerate(GOLD_DAILY_POLL_OPTIONS)
            },
            "settled": False,
        })
    except Exception:
        await _release_gold_bot_event(f"morning:{date_key}")
        raise
    return True


async def run_gold_bot_checks(now_vn: DateTime | None = None) -> None:
    """Một vòng kiểm tra của bot tự động (tách riêng để test gọi trực tiếp)."""
    ticker = await get_gold_ticker_payload()
    if not ticker.get("available"):
        return
    now_vn = now_vn or DateTime.now(VN_TIMEZONE)
    await check_gold_price_alert(ticker, now_vn)
    await check_personal_gold_alerts(ticker)
    await maybe_post_morning_brief(ticker, now_vn)


async def gold_bot_automation_loop() -> None:
    """Tác vụ nền giữ phòng gold-signals tự sống, không cần mở dashboard."""
    while True:
        try:
            await ensure_gold_bot_account()
            await run_gold_bot_checks()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Gold bot automation check failed; will retry next cycle.")
        await asyncio.sleep(GOLD_BOT_ALERT_INTERVAL_SECONDS)



# ============================================================
# CẢNH BÁO GIÁ VÀNG CÁ NHÂN — đặt mốc GC=F, chạm là bot nhắn
# riêng + báo đẩy. Một lần rồi tắt, hoặc lặp lại khi giá quay
# qua mốc rồi chạm lại (chống báo trùng mỗi vòng kiểm tra).
# ============================================================


def present_gold_alert(alert: dict) -> dict:
    created_at = alert.get("created_at")
    triggered_at = alert.get("triggered_at")
    return {
        "id": str(alert.get("_id")),
        "symbol": alert.get("symbol", "GC=F"),
        "direction": alert.get("direction", "above"),
        "target_price": alert.get("target_price"),
        "repeat": bool(alert.get("repeat")),
        "active": bool(alert.get("active")),
        "created_at": created_at.isoformat() if isinstance(created_at, datetime.datetime) else "",
        "triggered_at": triggered_at.isoformat() if isinstance(triggered_at, datetime.datetime) else "",
        "last_price": alert.get("last_price"),
    }


@app.get("/api/gold/alerts")
async def list_gold_alerts(username: Annotated[str, Depends(get_current_username)]):
    try:
        alerts = await gold_alert_collection.find(
            {"username": username}
        ).sort("created_at", -1).to_list(length=MAX_GOLD_ALERTS_PER_USER)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải cảnh báo giá vàng.") from exc
    return {"alerts": [present_gold_alert(alert) for alert in alerts]}


@app.post("/api/gold/alerts", status_code=201)
async def create_gold_alert(
    data: GoldAlertSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    try:
        total = await gold_alert_collection.count_documents({"username": username})
        if total >= MAX_GOLD_ALERTS_PER_USER:
            raise HTTPException(
                status_code=429,
                detail=f"Bạn đã có {MAX_GOLD_ALERTS_PER_USER} cảnh báo. Hãy xóa bớt trước nhé.",
            )
        document = {
            "username": username,
            "symbol": data.symbol,
            "direction": data.direction,
            "target_price": round(float(data.target_price), 2),
            "repeat": bool(data.repeat),
            "active": True,
            "armed": True,
            "created_at": datetime.datetime.now(datetime.timezone.utc),
            "triggered_at": None,
            "last_price": None,
        }
        result = await gold_alert_collection.insert_one(document)
        document["_id"] = result.inserted_id
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tạo cảnh báo giá vàng.") from exc
    return {"status": "ok", "alert": present_gold_alert(document)}


@app.post("/api/gold/alerts/{alert_id}/toggle")
async def toggle_gold_alert(
    alert_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not ObjectId.is_valid(alert_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    try:
        alert = await gold_alert_collection.find_one(
            {"_id": ObjectId(alert_id), "username": username}
        )
        if not alert:
            raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
        new_active = not bool(alert.get("active"))
        await gold_alert_collection.update_one(
            {"_id": alert["_id"]},
            {"$set": {"active": new_active, "armed": True}},
        )
        alert["active"] = new_active
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể cập nhật cảnh báo.") from exc
    return {"status": "ok", "alert": present_gold_alert(alert)}


@app.delete("/api/gold/alerts/{alert_id}")
async def delete_gold_alert(
    alert_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not ObjectId.is_valid(alert_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    try:
        result = await gold_alert_collection.delete_one(
            {"_id": ObjectId(alert_id), "username": username}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xóa cảnh báo.") from exc
    if not getattr(result, "deleted_count", 0):
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    return {"status": "ok"}


async def _notify_gold_alert(alert: dict, price: float) -> None:
    """Bot nhắn riêng vào cuộc trò chuyện với người dùng + báo đẩy."""
    username = alert["username"]
    direction_text = "chạm lên" if alert["direction"] == "above" else "chạm xuống"
    content = (
        f"🔔 Cảnh báo giá vàng: GC=F vừa {direction_text} mốc "
        f"${alert['target_price']:,.2f} (giá hiện tại ${price:,.2f})."
    )
    await ensure_gold_bot_account()
    room = private_room_id(GOLD_BOT_USERNAME, username)
    now = datetime.datetime.now(datetime.timezone.utc)
    message = {
        "type": "chat",
        "room": room,
        "sender": GOLD_BOT_USERNAME,
        "content": content,
        "is_bot": True,
        "timestamp": now.astimezone(VN_TIMEZONE).strftime("%H:%M"),
        "created_at": now,
        "is_edited": False,
        "is_deleted": False,
        "is_pinned": False,
        "delivered_to": [],
        "read_by": {},
        "reactions": {},
    }
    result = await message_collection.insert_one(message)
    message["_id"] = str(result.inserted_id)
    message["created_at"] = now.isoformat()
    await manager.broadcast_to_room(room, message)
    await manager.send_to_user_anywhere(username, {
        "type": "gold_alert_triggered",
        "alert_id": str(alert["_id"]),
        "room": room,
        "price": price,
    })
    if not await manager.is_user_in_room(room, username):
        await send_push_to_user(
            username, "🔔 Cảnh báo giá vàng", content,
            url=f"/?open=chat&room={urllib.parse.quote(room)}",
            tag=f"gold-alert-{alert['_id']}", kind="gold_alert",
            urgency="high",
        )


async def check_personal_gold_alerts(ticker: dict) -> int:
    """Kiểm tra cảnh báo cá nhân theo giá GC=F mới nhất. Trả số đã kích hoạt."""
    if not ticker.get("available"):
        return 0
    price = float(ticker["price"])
    try:
        alerts = await gold_alert_collection.find(
            {"active": True, "symbol": "GC=F"}
        ).to_list(length=5000)
    except PyMongoError:
        logger.warning("Không tải được cảnh báo giá vàng cá nhân.", exc_info=True)
        return 0
    triggered = 0
    now = datetime.datetime.now(datetime.timezone.utc)
    for alert in alerts:
        target = float(alert.get("target_price") or 0)
        if target <= 0:
            continue
        crossed = price >= target if alert.get("direction") == "above" else price <= target
        if not crossed:
            # Giá quay lại phía bên kia mốc: nạp lại cảnh báo lặp.
            if alert.get("repeat") and not alert.get("armed", True):
                try:
                    await gold_alert_collection.update_one(
                        {"_id": alert["_id"]}, {"$set": {"armed": True}}
                    )
                except PyMongoError:
                    pass
            continue
        # Giành quyền kích hoạt nguyên tử để không báo trùng khi
        # nhiều vòng kiểm tra/tiến trình chạy cùng lúc.
        if alert.get("repeat"):
            claim_query = {
                "_id": alert["_id"], "active": True,
                "$or": [{"armed": True}, {"armed": {"$exists": False}}],
            }
            claim_update = {"$set": {
                "armed": False, "triggered_at": now, "last_price": price,
            }}
        else:
            claim_query = {"_id": alert["_id"], "active": True}
            claim_update = {"$set": {
                "active": False, "armed": False,
                "triggered_at": now, "last_price": price,
            }}
        try:
            result = await gold_alert_collection.update_one(claim_query, claim_update)
        except PyMongoError:
            continue
        if not getattr(result, "modified_count", 0):
            continue
        triggered += 1
        try:
            await _notify_gold_alert(alert, price)
        except Exception:
            logger.warning(
                "Không gửi được cảnh báo giá vàng cho %s.",
                alert.get("username"), exc_info=True,
            )
    return triggered


@app.post("/api/bot/gold-signal")
async def receive_gold_signal(data: GoldSignalSchema, request: Request):
    """Nhận tín hiệu từ ứng dụng giá vàng và đăng vào phòng gold-signals.

    Xác thực bằng header X-Bot-Secret khớp BOT_SECRET của backend chat
    (không dùng tài khoản người dùng). BOT_SECRET chưa cấu hình → 503,
    secret sai/thiếu → 401, cả hai đều không tạo tin. Tin hợp lệ được lưu
    như tin chat thường (sender=goldbot) và broadcast realtime qua
    WebSocket tới mọi người đang mở phòng.
    """
    if not BOT_SECRET:
        raise HTTPException(
            status_code=503,
            detail="BOT_SECRET chưa được cấu hình trên máy chủ chat.",
        )
    provided_secret = request.headers.get("x-bot-secret", "")
    if not provided_secret or not hmac.compare_digest(provided_secret, BOT_SECRET):
        raise HTTPException(status_code=401, detail="Bot secret không hợp lệ.")
    if data.room != GOLD_SIGNALS_ROOM:
        raise HTTPException(status_code=400, detail="Bot chỉ được đăng vào phòng gold-signals.")
    message = await post_gold_bot_message(
        data.title, data.body, signal_type=data.type, source=data.source
    )
    return {"ok": True, "message_id": message["_id"]}


@app.get("/api/messages/{room}")
async def get_messages(
    room: str,
    username: Annotated[str, Depends(get_current_username)],
    limit: int = Query(default=50, ge=1, le=100),
    before: str | None = Query(default=None),
):
    """Lịch sử tin nhắn có phân trang con trỏ: truyền `before` = _id của tin
    cũ nhất đang hiển thị để tải thêm tin cũ hơn; `limit` tối đa 100."""
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    query: dict = {"room": room}
    if before is not None:
        if not ObjectId.is_valid(before):
            raise HTTPException(status_code=400, detail="Mã tin nhắn phân trang không hợp lệ.")
        query["_id"] = {"$lt": ObjectId(before)}
    try:
        cursor = message_collection.find(query).sort("_id", -1).limit(limit)
        messages = await cursor.to_list(length=limit)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải tin nhắn.") from exc
    for message in messages:
        present_message(message)
    messages.reverse()
    return messages


@app.get("/api/messages/{room}/pinned")
async def get_pinned_messages(room: str, username: Annotated[str, Depends(get_current_username)]):
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    try:
        cursor = (
            message_collection.find({"room": room, "is_pinned": True, "is_deleted": {"$ne": True}})
            .sort("_id", -1)
            .limit(50)
        )
        messages = await cursor.to_list(length=50)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải tin nhắn đã ghim.") from exc
    for message in messages:
        message["_id"] = str(message["_id"])
        message["reactions"] = build_message_reaction_summary(message.get("reactions", {}))
        message["is_pinned"] = True
    messages.reverse()
    return messages


def build_shared_content(messages: list[dict]) -> dict[str, list[dict[str, str]]]:
    images: list[dict[str, str]] = []
    links: list[dict[str, str]] = []
    image_extensions = (".jpg", ".jpeg", ".png", ".gif", ".webp")
    link_pattern = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

    for message in messages:
        content = message.get("content")
        if not isinstance(content, str) or message.get("is_deleted"):
            continue
        item = {
            "id": str(message.get("_id", "")),
            "sender": str(message.get("sender", "")),
            "timestamp": str(message.get("timestamp", "")),
        }
        if content.startswith("/uploads/") and content.lower().endswith(image_extensions):
            images.append({**item, "url": content})
        for match in link_pattern.finditer(content):
            url = match.group(0).rstrip(".,;:!?)]}")
            if url:
                links.append({**item, "url": url})

    return {"images": images, "links": links}


@app.get("/api/messages/{room}/shared")
async def get_shared_room_content(
    room: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    query = {
        "$and": [
            {"$or": [{"room": room}, {"room_id": room}]},
            {"is_deleted": {"$ne": True}},
            {"content": {"$regex": r"^/uploads/|https?://", "$options": "i"}},
        ]
    }
    try:
        cursor = message_collection.find(query).sort("_id", -1).limit(1000)
        messages = await cursor.to_list(length=1000)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải ảnh và liên kết đã chia sẻ.") from exc
    return build_shared_content(messages)


@app.get("/api/messages/{room}/search")
async def search_room_messages(
    room: str,
    username: Annotated[str, Depends(get_current_username)],
    q: str = Query(min_length=2, max_length=100),
    sender: str | None = Query(default=None, min_length=3, max_length=30),
    date_from: date | None = None,
    date_to: date | None = None,
):
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=400, detail="Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.")
    if len(q.strip()) < 2:
        raise HTTPException(status_code=400, detail="Từ khóa cần có ít nhất 2 ký tự.")
    if date_to == date.max:
        raise HTTPException(status_code=400, detail="Ngày kết thúc không hợp lệ.")
    query: dict = {
        "room": room,
        "content": {"$regex": re.escape(q.strip()), "$options": "i"},
        "is_deleted": {"$ne": True},
    }
    if sender:
        query["sender"] = sender
    object_id_range: dict = {}
    if date_from:
        start = DateTime.combine(date_from, datetime_time.min, tzinfo=timezone.utc)
        object_id_range["$gte"] = ObjectId.from_datetime(start)
    if date_to:
        end = DateTime.combine(date_to + timedelta(days=1), datetime_time.min, tzinfo=timezone.utc)
        object_id_range["$lt"] = ObjectId.from_datetime(end)
    if object_id_range:
        query["_id"] = object_id_range
    try:
        messages = await (
            message_collection.find(query)
            .sort("_id", -1)
            .limit(50)
            .to_list(length=50)
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tìm tin nhắn.") from exc
    for message in messages:
        message["_id"] = str(message["_id"])
        message["reactions"] = build_message_reaction_summary(message.get("reactions", {}))
        message["is_pinned"] = bool(message.get("is_pinned"))
    return messages


@app.get("/api/messages/{room}/by-id/{message_id}")
async def get_room_message(
    room: str,
    message_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    if not ObjectId.is_valid(message_id):
        raise HTTPException(status_code=400, detail="Mã tin nhắn không hợp lệ.")
    try:
        message = await message_collection.find_one({
            "_id": ObjectId(message_id),
            "room": room,
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải tin nhắn.") from exc
    if not message:
        raise HTTPException(status_code=404, detail="Không tìm thấy tin nhắn trong cuộc trò chuyện.")
    return present_message(message)


@app.post("/api/messages/{room}/polls", status_code=201)
async def create_poll(
    room: str,
    data: PollCreateSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    """Tạo bình chọn trong phòng chat và phát realtime cho mọi người đang mở phòng."""
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    if not await allow_chat_message(room, username):
        raise HTTPException(status_code=429, detail="Bạn gửi quá nhanh. Vui lòng chờ vài giây.")
    now = datetime.datetime.now(datetime.timezone.utc)
    message = {
        "type": "chat",
        "room": room,
        "sender": username,
        "content": f"📊 Bình chọn: {data.question}",
        "timestamp": now.strftime("%H:%M"),
        "created_at": now,
        "is_edited": False,
        "is_deleted": False,
        "is_pinned": False,
        "delivered_to": [],
        "read_by": {},
        "mentions": extract_mentions(data.question),
        "poll": {
            "question": data.question,
            "options": [
                {"id": f"opt{index + 1}", "text": text}
                for index, text in enumerate(data.options)
            ],
            "votes": {},
            "closed": False,
            "created_by": username,
        },
    }
    try:
        result = await message_collection.insert_one(message)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tạo bình chọn.") from exc
    message["_id"] = result.inserted_id
    present_message(message)
    await manager.broadcast_to_room(room, message)
    return message


@app.post("/api/messages/{room}/polls/{message_id}/vote")
async def vote_poll(
    room: str,
    message_id: str,
    data: PollVoteSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    """Bỏ phiếu (bấm lại lựa chọn khác để đổi phiếu) và phát kết quả realtime."""
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    if not ObjectId.is_valid(message_id):
        raise HTTPException(status_code=400, detail="Mã bình chọn không hợp lệ.")
    query = {"_id": ObjectId(message_id), "room": room, "is_deleted": {"$ne": True}}
    try:
        message = await message_collection.find_one(query)
        if not message or not isinstance(message.get("poll"), dict):
            raise HTTPException(status_code=404, detail="Không tìm thấy bình chọn trong cuộc trò chuyện.")
        poll = message["poll"]
        if poll.get("closed"):
            raise HTTPException(status_code=409, detail="Bình chọn này đã đóng.")
        option_ids = {option.get("id") for option in poll.get("options", []) if isinstance(option, dict)}
        if data.option_id not in option_ids:
            raise HTTPException(status_code=400, detail="Lựa chọn bình chọn không hợp lệ.")
        vote_key = hashlib.sha256(username.encode("utf-8")).hexdigest()
        result = await message_collection.update_one(
            query,
            {"$set": {f"poll.votes.{vote_key}": {
                "username": username, "option_id": data.option_id,
            }}},
        )
        if not result.matched_count:
            raise HTTPException(status_code=404, detail="Không tìm thấy bình chọn trong cuộc trò chuyện.")
        updated = await message_collection.find_one(query)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể ghi phiếu bầu.") from exc
    presented = present_poll(updated.get("poll") if updated else poll)
    await manager.broadcast_to_room(room, {
        "type": "poll_update", "_id": message_id, "poll": presented,
    })
    return {"ok": True, "poll": presented}


@app.post("/api/messages/{room}/polls/{message_id}/close")
async def close_poll(
    room: str,
    message_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    """Đóng bình chọn — chỉ người tạo mới được đóng."""
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    if not ObjectId.is_valid(message_id):
        raise HTTPException(status_code=400, detail="Mã bình chọn không hợp lệ.")
    query = {"_id": ObjectId(message_id), "room": room, "is_deleted": {"$ne": True}}
    try:
        message = await message_collection.find_one(query)
        if not message or not isinstance(message.get("poll"), dict):
            raise HTTPException(status_code=404, detail="Không tìm thấy bình chọn trong cuộc trò chuyện.")
        if message["poll"].get("created_by") != username:
            raise HTTPException(status_code=403, detail="Chỉ người tạo mới đóng được bình chọn.")
        await message_collection.update_one(query, {"$set": {"poll.closed": True}})
        updated = await message_collection.find_one(query)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể đóng bình chọn.") from exc
    presented = present_poll(updated.get("poll") if updated else message["poll"])
    await manager.broadcast_to_room(room, {
        "type": "poll_update", "_id": message_id, "poll": presented,
    })
    return {"ok": True, "poll": presented}


@app.post("/api/messages/{room}/forward", status_code=201)
async def forward_message(
    room: str,
    data: ForwardMessageSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    """Chuyển tiếp một tin nhắn sang phòng khác mà người dùng thuộc về."""
    if data.target_room == room:
        raise HTTPException(status_code=400, detail="Hãy chọn cuộc trò chuyện đích khác phòng hiện tại.")
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện nguồn.")
    if not await is_room_member(data.target_room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện đích.")
    if not ObjectId.is_valid(data.message_id):
        raise HTTPException(status_code=400, detail="Mã tin nhắn không hợp lệ.")
    if not await allow_chat_message(data.target_room, username):
        raise HTTPException(status_code=429, detail="Bạn gửi quá nhanh. Vui lòng chờ vài giây.")
    try:
        source = await message_collection.find_one({
            "_id": ObjectId(data.message_id),
            "room": room,
            "is_deleted": {"$ne": True},
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải tin nhắn gốc.") from exc
    if not source:
        raise HTTPException(status_code=404, detail="Tin nhắn gốc không còn khả dụng.")
    if source.get("poll"):
        raise HTTPException(status_code=400, detail="Bình chọn không chuyển tiếp được; hãy tạo bình chọn mới ở phòng đích.")
    now = datetime.datetime.now(datetime.timezone.utc)
    message = {
        "type": "chat",
        "room": data.target_room,
        "sender": username,
        "content": source.get("content", ""),
        "timestamp": now.strftime("%H:%M"),
        "created_at": now,
        "is_edited": False,
        "is_deleted": False,
        "is_pinned": False,
        "delivered_to": [],
        "read_by": {},
        "mentions": extract_mentions(source.get("content", "")),
        "forwarded_from": {
            "sender": source.get("sender", ""),
            "room": room,
            "message_id": str(source["_id"]),
        },
    }
    if source.get("title"):
        message["title"] = source["title"]
    try:
        result = await message_collection.insert_one(message)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể chuyển tiếp tin nhắn.") from exc
    message["_id"] = result.inserted_id
    present_message(message)
    await manager.broadcast_to_room(data.target_room, message)
    return message


@app.get("/api/chat-state")
async def get_chat_state(username: Annotated[str, Depends(get_current_username)]):
    try:
        preferences = await chat_state_collection.find_one({"_id": username}) or {}
        requested_pinned_rooms = preferences.get("pinned_rooms", [])
        rooms = await available_chat_rooms(username, requested_pinned_rooms)
        pinned_rooms = [
            room for room in requested_pinned_rooms
            if room in rooms
        ]
        unread_counts: dict[str, int] = {}
        for room in rooms:
            cursor_id = chat_room_state_id(username, room)
            cursor_state = await chat_state_collection.find_one({"_id": cursor_id})
            unread_query = {
                "room": room,
                "sender": {"$ne": username},
                "is_deleted": {"$ne": True},
            }
            read_cursor = cursor_state.get("read_cursor", "") if cursor_state else ""
            if ObjectId.is_valid(read_cursor):
                unread_query["_id"] = {"$gt": ObjectId(read_cursor)}
            unread_count = await message_collection.count_documents(unread_query)
            if unread_count:
                unread_counts[room] = unread_count
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải trạng thái cuộc trò chuyện.") from exc
    return {
        "pinned_rooms": pinned_rooms,
        "unread_counts": unread_counts,
        "total_unread": sum(unread_counts.values()),
    }


@app.put("/api/chat-state/pinned")
async def set_pinned_room(
    data: PinnedRoomSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    if not await is_room_member(data.room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    operation = "$addToSet" if data.pinned else "$pull"
    try:
        await chat_state_collection.update_one(
            {"_id": username},
            {operation: {"pinned_rooms": data.room}},
            upsert=True,
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể cập nhật cuộc trò chuyện đã ghim.") from exc
    return {"room": data.room, "pinned": data.pinned}


@app.post("/api/chat-state/read/{room}")
async def mark_chat_read(
    room: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not await is_room_member(room, username):
        raise HTTPException(status_code=403, detail="Bạn không thuộc cuộc trò chuyện này.")
    try:
        latest = await message_collection.find_one(
            {"room": room}, {"_id": 1}, sort=[("_id", -1)]
        )
        if not latest:
            latest_id = ObjectId.from_datetime(
                datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
            )
        else:
            latest_id = latest["_id"]
        read_cursor = str(latest_id)
        await chat_state_collection.update_one(
            {"_id": chat_room_state_id(username, room)},
            {
                "$set": {
                    "username": username,
                    "room": room,
                    "read_cursor": read_cursor,
                }
            },
            upsert=True,
        )
        reader_key = hashlib.sha256(username.encode("utf-8")).hexdigest()
        await message_collection.update_many(
            {
                "room": room,
                "_id": {"$lte": latest_id},
                "sender": {"$ne": username},
                "is_deleted": {"$ne": True},
            },
            {"$set": {f"read_by.{reader_key}": username}},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể cập nhật trạng thái đã đọc.") from exc
    await manager.broadcast_to_room(room, {"type": "read_receipt", "reader": username})
    return {"status": "ok", "read_cursor": read_cursor}


async def require_world_room(other_username: str, username: str) -> str:
    if other_username == username:
        raise HTTPException(status_code=400, detail="Thế giới chung cần có hai tài khoản khác nhau.")
    room = private_room_id(username, other_username)
    if not await is_room_member(room, username):
        raise HTTPException(status_code=404, detail="Không tìm thấy cuộc trò chuyện này.")
    return room


@app.get("/api/world/{other_username}")
async def get_private_world(
    other_username: str,
    username: Annotated[str, Depends(get_current_username)],
    timezone_offset_minutes: int = Query(default=0, ge=-840, le=840),
):
    room = await require_world_room(other_username, username)
    try:
        message_count = await message_collection.count_documents({"room": room})
        memory_count = await world_memory_collection.count_documents({"room": room})
        game_count = await world_game_collection.count_documents({"room": room})
        pet = await world_pet_collection.find_one({"room": room})
        cursor = (
            world_memory_collection.find({"room": room})
            .sort("created_at", -1)
            .limit(50)
        )
        memories = await cursor.to_list(length=50)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải thế giới chung.") from exc

    for memory in memories:
        memory["id"] = str(memory.pop("_id"))
        if isinstance(memory.get("created_at"), datetime.datetime):
            memory["created_at"] = memory["created_at"].isoformat()
    return {
        "world": build_world_progress(message_count, memory_count, game_count),
        "stats": {
            "messages": message_count,
            "memories": memory_count,
            "games": game_count,
        },
        "memories": memories,
        "memories_truncated": memory_count > len(memories),
        "pet": present_shared_pet(pet, timezone_offset_minutes=timezone_offset_minutes),
    }


@app.post("/api/world/{other_username}/pet", status_code=201)
async def create_shared_pet(
    other_username: str,
    data: SharedPetCreateSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    room = await require_world_room(other_username, username)
    now = datetime.datetime.now(datetime.timezone.utc)
    pet = {
        "room": room,
        "name": data.name,
        "species": data.species,
        "created_by": username,
        "created_at": now,
        "experience": 0,
        "affection": 0,
        "interactions": 0,
        "last_action": "",
        "timezone_offset_minutes": data.timezone_offset_minutes,
        **PET_NEED_DEFAULTS,
        "last_updated": now,
        "last_actions": {},
    }
    try:
        await world_pet_collection.update_one(
            {"room": room},
            {"$setOnInsert": pet},
            upsert=True,
        )
        pet = await world_pet_collection.find_one({"room": room})
    except DuplicateKeyError:
        try:
            pet = await world_pet_collection.find_one({"room": room})
        except PyMongoError as exc:
            raise HTTPException(status_code=503, detail="Không thể tạo thú cưng chung.") from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tạo thú cưng chung.") from exc
    presented_pet = present_shared_pet(pet)
    await manager.broadcast_to_room(room, {
        "type": "shared_pet_update",
        "room": room,
        "pet": presented_pet,
        "message": f"{pet['name']} vừa được nhận nuôi!",
    })
    return {"pet": presented_pet}


@app.get("/api/world/{other_username}/pet")
async def get_shared_pet(
    other_username: str,
    username: Annotated[str, Depends(get_current_username)],
    timezone_offset_minutes: int = Query(default=0, ge=-840, le=840),
):
    room = await require_world_room(other_username, username)
    try:
        pet = await world_pet_collection.find_one({"room": room})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải thú cưng chung.") from exc
    return {
        "pet": present_shared_pet(
            pet,
            timezone_offset_minutes=timezone_offset_minutes,
        )
    }


@app.post("/api/world/{other_username}/pet/actions")
async def interact_with_shared_pet(
    other_username: str,
    data: SharedPetActionSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    room = await require_world_room(other_username, username)
    now = datetime.datetime.now(datetime.timezone.utc)
    account_key = hashlib.sha256(username.encode("utf-8")).hexdigest()
    cooldown_path = f"last_actions.{account_key}"
    action = PET_ACTIONS[data.action]
    try:
        pet = None
        for _ in range(5):
            current_pet = await world_pet_collection.find_one({"room": room})
            if not current_pet:
                raise HTTPException(status_code=404, detail="Cuộc trò chuyện này chưa có thú cưng.")
            timezone_offset_minutes = current_pet.get(
                "timezone_offset_minutes",
                data.timezone_offset_minutes,
            )
            evolved_pet = apply_shared_pet_action(
                current_pet,
                data.action,
                now,
                timezone_offset_minutes,
            )
            if evolved_pet["sleeping"] and data.action != "pet":
                raise HTTPException(
                    status_code=409,
                    detail="Bé đang ngủ ngon; hãy để bé nghỉ rồi quay lại sau nhé.",
                )
            last_updated_filter = (
                {"last_updated": current_pet["last_updated"]}
                if current_pet.get("last_updated") is not None
                else {"last_updated": {"$exists": False}}
            )
            cooldown_before = now - datetime.timedelta(seconds=PET_ACTION_COOLDOWN_SECONDS)
            pet = await world_pet_collection.find_one_and_update(
                {
                    "$and": [
                        {"room": room, **last_updated_filter},
                        {
                            "$or": [
                                {cooldown_path: {"$exists": False}},
                                {cooldown_path: {"$lte": cooldown_before}},
                            ]
                        },
                    ]
                },
                {
                    "$set": {
                        cooldown_path: now,
                        "last_action": data.action,
                        "last_action_at": now,
                        "last_updated": now,
                        "timezone_offset_minutes": timezone_offset_minutes,
                        **{
                            key: evolved_pet[key]
                            for key in PET_NEED_DEFAULTS
                        },
                    },
                    "$inc": {
                        "experience": action["experience"],
                        "affection": action["affection"],
                        "interactions": 1,
                    },
                },
                return_document=ReturnDocument.AFTER,
            )
            if pet:
                break
            latest_pet = await world_pet_collection.find_one(
                {"room": room},
                {"_id": 0, cooldown_path: 1},
            )
            last_action_at = latest_pet.get("last_actions", {}).get(account_key) if latest_pet else None
            if last_action_at:
                if last_action_at.tzinfo is None:
                    last_action_at = last_action_at.replace(tzinfo=datetime.timezone.utc)
                if last_action_at > cooldown_before:
                    raise HTTPException(
                        status_code=429,
                        detail="Bé cần nghỉ một chút trước khi chơi tiếp nhé.",
                    )
        if not pet:
            raise HTTPException(status_code=409, detail="Bé vừa được chăm; vui lòng thử lại.")
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tương tác với thú cưng.") from exc
    presented_pet = present_shared_pet(pet)
    message = f"{pet['name']} {action['message']}!"
    await manager.broadcast_to_room(room, {
        "type": "shared_pet_update",
        "room": room,
        "pet": presented_pet,
        "message": message,
    })
    return {"pet": presented_pet, "message": message}


@app.post("/api/world/{other_username}/memories", status_code=201)
async def save_world_memory(
    other_username: str,
    data: WorldMemorySchema,
    username: Annotated[str, Depends(get_current_username)],
):
    room = await require_world_room(other_username, username)
    source_excerpt = ""
    if data.message_id is not None:
        if not ObjectId.is_valid(data.message_id):
            raise HTTPException(status_code=400, detail="Tin nhắn được chọn không hợp lệ.")
        try:
            source_message = await message_collection.find_one({
                "_id": ObjectId(data.message_id),
                "room": room,
                "is_deleted": {"$ne": True},
            })
        except PyMongoError as exc:
            raise HTTPException(status_code=503, detail="Không thể lưu kỷ niệm.") from exc
        if not source_message:
            raise HTTPException(status_code=404, detail="Tin nhắn không còn khả dụng để lưu.")
        source_excerpt = source_message.get("content", "")[:240]

    memory = {
        "room": room,
        "created_by": username,
        "title": data.title,
        "note": data.note,
        "source_message_id": data.message_id,
        "source_excerpt": source_excerpt,
        "created_at": datetime.datetime.now(datetime.timezone.utc),
    }
    try:
        result = await world_memory_collection.insert_one(memory)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể lưu kỷ niệm.") from exc
    memory["id"] = str(result.inserted_id)
    memory.pop("_id", None)
    memory["created_at"] = memory["created_at"].isoformat()
    return {"memory": memory}


@app.delete("/api/world/{other_username}/memories/{memory_id}")
async def delete_world_memory(
    other_username: str,
    memory_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    room = await require_world_room(other_username, username)
    if not ObjectId.is_valid(memory_id):
        raise HTTPException(status_code=400, detail="Mã kỷ niệm không hợp lệ.")
    try:
        result = await world_memory_collection.delete_one({
            "_id": ObjectId(memory_id),
            "room": room,
            "created_by": username,
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xóa kỷ niệm.") from exc
    if not result.deleted_count:
        raise HTTPException(status_code=404, detail="Không tìm thấy kỷ niệm của bạn.")
    return {"status": "ok"}


@app.get("/api/profile/{username}")
async def get_profile(
    username: str,
    current_username: Annotated[str, Depends(get_current_username)],
):
    try:
        user = await user_collection.find_one(
            {"username": username}, {"password": 0}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải hồ sơ.") from exc
    if not user:
        raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
    user.pop("password", None)
    if username != current_username:
        user.pop("phone", None)
    user["_id"] = str(user["_id"])
    if isinstance(user.get("created_at"), datetime.datetime):
        user["created_at"] = user["created_at"].strftime("%Y-%m-%d %H:%M")
    return user


@app.put("/api/profile/{username}")
async def update_profile(
    username: str,
    data: UpdateProfileSchema,
    current_username: Annotated[str, Depends(get_current_username)],
):
    if username != current_username:
        raise HTTPException(status_code=403, detail="Bạn chỉ có thể cập nhật hồ sơ của mình.")
    try:
        if data.phone and await user_collection.find_one(
            {"phone": data.phone, "username": {"$ne": current_username}},
            {"_id": 1},
        ):
            raise HTTPException(status_code=409, detail="Số điện thoại đã được tài khoản khác sử dụng.")
        profile_updates = {"bio": data.bio.strip(), "avatar_url": data.avatar_url}
        if data.display_name is not None:
            profile_updates["display_name"] = data.display_name.strip()
        update_document = {"$set": profile_updates}
        if data.phone:
            profile_updates["phone"] = data.phone
        elif data.phone == "":
            update_document["$unset"] = {"phone": ""}
        await user_collection.update_one(
            {"username": current_username},
            update_document,
        )
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Số điện thoại đã được tài khoản khác sử dụng.") from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể cập nhật hồ sơ.") from exc
    return {"status": "ok", "message": "Cập nhật trang cá nhân thành công!"}



async def _read_profile_image_upload(file) -> tuple[bytes, str]:
    content_type = (getattr(file, "content_type", "") or "").split(";")[0].strip().lower()
    signature_matches = STORY_IMAGE_SIGNATURES.get(content_type)
    if not signature_matches:
        await file.close()
        raise HTTPException(status_code=400, detail="Chỉ nhận ảnh JPEG, PNG hoặc WebP.")
    chunks, total = [], 0
    try:
        while chunk := await file.read(64 * 1024):
            total += len(chunk)
            if total > MAX_PROFILE_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="Ảnh vượt quá giới hạn 1,5 MB. Hãy chọn ảnh nhỏ hơn.")
            chunks.append(chunk)
    finally:
        await file.close()
    image_data = b"".join(chunks)
    if not image_data or not signature_matches(image_data[:16]):
        raise HTTPException(status_code=400, detail="Nội dung tệp không phải ảnh hợp lệ.")
    return image_data, content_type


async def _save_profile_media(username: str, kind: str, file) -> str:
    image_data, content_type = await _read_profile_image_upload(file)
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        await profile_media_collection.update_one(
            {"username": username, "kind": kind},
            {"$set": {"image": image_data, "content_type": content_type, "updated_at": now}},
            upsert=True,
        )
        url = f"/api/profile/{username}/{kind}?v={int(now.timestamp())}"
        field = "avatar_url" if kind == "avatar" else "cover_url"
        await user_collection.update_one({"username": username}, {"$set": {field: url}})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể lưu ảnh.") from exc
    return url


@app.post("/api/profile/me/avatar")
async def upload_my_avatar(
    file: Annotated[UploadFile, File()],
    username: Annotated[str, Depends(get_current_username)],
):
    url = await _save_profile_media(username, "avatar", file)
    return {"status": "ok", "avatar_url": url}


@app.post("/api/profile/me/cover")
async def upload_my_cover(
    file: Annotated[UploadFile, File()],
    username: Annotated[str, Depends(get_current_username)],
):
    url = await _save_profile_media(username, "cover", file)
    return {"status": "ok", "cover_url": url}


@app.get("/api/profile/{username}/avatar")
async def get_profile_avatar(username: str, current: Annotated[str, Depends(get_current_username)]):
    return await _profile_media_response(username, "avatar")


@app.get("/api/profile/{username}/cover")
async def get_profile_cover(username: str, current: Annotated[str, Depends(get_current_username)]):
    return await _profile_media_response(username, "cover")


async def _profile_media_response(username: str, kind: str):
    try:
        media = await profile_media_collection.find_one({"username": username, "kind": kind})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải ảnh.") from exc
    if not media or not media.get("image"):
        raise HTTPException(status_code=404, detail="Chưa có ảnh.")
    return Response(
        content=bytes(media["image"]),
        media_type=media.get("content_type", "image/jpeg"),
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/profile/{username}/page")
async def get_profile_page(
    username: str,
    current_username: Annotated[str, Depends(get_current_username)],
):
    try:
        user = await user_collection.find_one({"username": username}, {"password": 0, "phone": 0})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải trang cá nhân.") from exc
    if not user:
        raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        post_count = await feed_post_collection.count_documents({"username": username})
        stories = await story_collection.find(
            {"username": username, "expires_at": {"$gt": now}}, {"image": 0}
        ).sort("created_at", 1).to_list(length=100)
        friend_requests = await friend_request_collection.find(
            {"status": "accepted", "$or": [{"sender": username}, {"recipient": username}]}
        ).to_list(length=5000)
        try:
            follower_count = await follow_collection.count_documents({"followee": username})
            following_count = await follow_collection.count_documents({"follower": username})
        except Exception:
            follower_count = following_count = 0
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải trang cá nhân.") from exc
    created_at = user.get("created_at")
    return {
        "profile": {
            "username": username,
            "display_name": user.get("display_name") or username,
            "bio": user.get("bio", ""),
            "avatar_url": user.get("avatar_url", ""),
            "cover_url": user.get("cover_url", ""),
            "created_at": created_at.isoformat() if isinstance(created_at, datetime.datetime) else "",
            "is_me": username == current_username,
        },
        "stats": {
            "post_count": post_count,
            "story_count": len(stories),
            "friend_count": len(friend_requests),
            "follower_count": follower_count,
            "following_count": following_count,
        },
        "relationship": await relationship_status(current_username, username),
        "stories": [present_story(story, current_username) for story in stories],
    }


@app.get("/api/profile/{username}/posts")
async def list_profile_posts(
    username: str,
    current_username: Annotated[str, Depends(get_current_username)],
    limit: Annotated[int, Query(ge=1, le=FEED_PAGE_SIZE_MAX)] = FEED_PAGE_SIZE_DEFAULT,
    cursor: str = "",
):
    query: dict = {"username": username}
    if cursor:
        if not ObjectId.is_valid(cursor):
            raise HTTPException(status_code=400, detail="Con trỏ phân trang không hợp lệ.")
        query["_id"] = {"$lt": ObjectId(cursor)}
    try:
        posts = await feed_post_collection.find(query, {"image": 0, "video": 0, "poster": 0}).sort("_id", -1).to_list(length=limit + 1)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải bài đăng.") from exc
    has_more = len(posts) > limit
    posts = posts[:limit]
    profiles = await _feed_profiles([username])
    return {
        "posts": [present_feed_post(post, current_username, profiles.get(username)) for post in posts],
        "next_cursor": str(posts[-1]["_id"]) if has_more and posts else None,
    }


@app.get("/api/friends/search")
async def search_friend_by_phone(
    phone: Annotated[str, Query(min_length=8, max_length=24)],
    username: Annotated[str, Depends(get_current_username)],
):
    try:
        normalized_phone = normalize_phone_number(phone)
        user = await user_collection.find_one(
            {"phone": normalized_phone},
            {"username": 1, "avatar_url": 1, "bio": 1, "_id": 0},
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tìm tài khoản.") from exc
    if not user or user["username"] == username:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản với số điện thoại này.")
    try:
        await chat_state_collection.update_one(
            {"_id": username},
            {"$addToSet": {"contacts": user["username"]}},
            upsert=True,
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể lưu liên hệ.") from exc
    user.pop("phone", None)
    return user


@app.get("/api/contacts")
async def get_contacts(username: Annotated[str, Depends(get_current_username)]):
    try:
        preferences = await chat_state_collection.find_one({"_id": username}) or {}
        contact_usernames = list(dict.fromkeys(preferences.get("contacts", [])))
        if not contact_usernames:
            return []
        users = await user_collection.find(
            {"username": {"$in": contact_usernames}},
            {"username": 1, "avatar_url": 1, "bio": 1, "_id": 0},
        ).to_list(length=5000)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải danh bạ.") from exc
    users_by_name = {user["username"]: user for user in users}
    return [users_by_name[name] for name in contact_usernames if name in users_by_name]


@app.post("/api/friend-requests", status_code=201)
async def send_friend_request(
    data: FriendRequestSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    try:
        target = await user_collection.find_one(
            {"phone": data.phone},
            {"username": 1, "_id": 0},
        )
        if not target or target["username"] == username:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản với số điện thoại này.")
        existing = await friend_request_collection.find_one({
            "$or": [
                {"sender": username, "recipient": target["username"]},
                {"sender": target["username"], "recipient": username},
            ],
        })
        if existing:
            status = existing.get("status", "pending")
            if status == "accepted":
                raise HTTPException(status_code=409, detail="Hai bạn đã là bạn bè.")
            if existing.get("recipient") == username:
                raise HTTPException(status_code=409, detail="Người này đã gửi lời mời kết bạn cho bạn.")
            raise HTTPException(status_code=409, detail="Bạn đã gửi lời mời kết bạn trước đó.")
        await friend_request_collection.insert_one({
            "sender": username,
            "recipient": target["username"],
            "status": "pending",
            "created_at": datetime.datetime.now(datetime.timezone.utc),
        })
    except HTTPException:
        raise
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Lời mời kết bạn đã được gửi trước đó.") from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể gửi lời mời kết bạn.") from exc
    await _notify_social(
        target["username"],
        {"type": "friend_request_new", "username": username},
        f"{username} đã gửi cho bạn lời mời kết bạn",
    )
    return {"status": "ok", "username": target["username"]}


@app.get("/api/friend-requests")
async def get_friend_requests(
    username: Annotated[str, Depends(get_current_username)],
):
    try:
        requests = await friend_request_collection.find({
            "recipient": username,
            "status": "pending",
        }).sort("created_at", -1).to_list(length=200)
        results = []
        for request in requests:
            sender = await user_collection.find_one(
                {"username": request["sender"]},
                {"username": 1, "avatar_url": 1, "bio": 1, "_id": 0},
            )
            if sender:
                results.append({
                    "id": str(request["_id"]),
                    **sender,
                })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải lời mời kết bạn.") from exc
    return results


@app.get("/api/friends")
async def get_friends(username: Annotated[str, Depends(get_current_username)]):
    try:
        requests = await friend_request_collection.find({
            "status": "accepted",
            "$or": [{"sender": username}, {"recipient": username}],
        }).to_list(length=5000)
        friends = []
        for request in requests:
            friend_username = (
                request["recipient"] if request["sender"] == username else request["sender"]
            )
            friend = await user_collection.find_one(
                {"username": friend_username},
                {"username": 1, "avatar_url": 1, "bio": 1, "_id": 0},
            )
            if friend:
                friends.append(friend)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải danh sách bạn bè.") from exc
    return friends


@app.post("/api/friend-requests/{request_id}/accept")
async def accept_friend_request(
    request_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not ObjectId.is_valid(request_id):
        raise HTTPException(status_code=400, detail="Mã lời mời không hợp lệ.")
    try:
        result = await friend_request_collection.update_one(
            {
                "_id": ObjectId(request_id),
                "recipient": username,
                "status": "pending",
            },
            {"$set": {"status": "accepted"}},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể chấp nhận lời mời.") from exc
    if not result.modified_count:
        raise HTTPException(status_code=404, detail="Lời mời không còn tồn tại.")
    try:
        accepted = await friend_request_collection.find_one({"_id": ObjectId(request_id)})
    except PyMongoError:
        accepted = None
    if accepted and accepted.get("sender"):
        my_name = await display_name_of(username)
        await _notify_social(
            accepted["sender"],
            {"type": "friend_request_accepted", "username": username},
            f"{my_name} đã chấp nhận lời mời kết bạn của bạn",
        )
    return {"status": "ok"}


@app.delete("/api/friend-requests/{request_id}")
async def decline_friend_request(
    request_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not ObjectId.is_valid(request_id):
        raise HTTPException(status_code=400, detail="Mã lời mời không hợp lệ.")
    try:
        result = await friend_request_collection.delete_one({
            "_id": ObjectId(request_id),
            "recipient": username,
            "status": "pending",
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể từ chối lời mời.") from exc
    if not result.deleted_count:
        raise HTTPException(status_code=404, detail="Lời mời không còn tồn tại.")
    return {"status": "ok"}


# ============================================================
# KẾT BẠN + THEO DÕI — kết bạn hai chiều (friend_requests),
# theo dõi một chiều (follows). Realtime qua inbox + báo đẩy.
# ============================================================


async def _friend_pair(username: str, other: str) -> dict | None:
    try:
        return await friend_request_collection.find_one({
            "$or": [
                {"sender": username, "recipient": other},
                {"sender": other, "recipient": username},
            ],
        })
    except Exception:
        return None


async def friend_usernames(username: str) -> set[str]:
    try:
        docs = await friend_request_collection.find({
            "status": "accepted",
            "$or": [{"sender": username}, {"recipient": username}],
        }).to_list(length=5000)
    except PyMongoError:
        return set()
    return {
        doc["recipient"] if doc["sender"] == username else doc["sender"]
        for doc in docs
    }


async def following_usernames(username: str) -> set[str]:
    try:
        docs = await follow_collection.find({"follower": username}).to_list(length=5000)
    except Exception:
        return set()
    return {doc["followee"] for doc in docs if doc.get("followee")}


async def relationship_status(me: str, other: str) -> dict:
    """Trạng thái quan hệ để trang cá nhân hiện đúng nút bấm."""
    if me == other:
        return {"friend_status": "self", "request_id": None,
                "following": False, "followed_by": False}
    pair = await _friend_pair(me, other)
    if pair and pair.get("status") == "accepted":
        friend_status, request_id = "friends", str(pair.get("_id") or "") or None
    elif pair and pair.get("sender") == me:
        friend_status, request_id = "outgoing", str(pair.get("_id") or "") or None
    elif pair:
        friend_status, request_id = "incoming", str(pair.get("_id") or "") or None
    else:
        friend_status, request_id = "none", None
    try:
        following = await follow_collection.find_one(
            {"follower": me, "followee": other}, {"_id": 1}
        ) is not None
        followed_by = await follow_collection.find_one(
            {"follower": other, "followee": me}, {"_id": 1}
        ) is not None
    except Exception:
        following = followed_by = False
    return {"friend_status": friend_status, "request_id": request_id,
            "following": following, "followed_by": followed_by}


async def _notify_social(target: str, event: dict, push_body: str) -> None:
    """Realtime qua inbox + báo đẩy cho sự kiện kết bạn/theo dõi."""
    await manager.send_to_user_anywhere(target, event)
    schedule_push(send_push_to_user(
        target, "KaratChat", push_body,
        url="/?open=friends", tag="social", kind="social",
    ))


async def _require_target_user(username: str, target: str) -> dict:
    if target == username:
        raise HTTPException(status_code=400, detail="Bạn không thể thao tác với chính mình.")
    if target == GOLD_BOT_USERNAME:
        raise HTTPException(status_code=400, detail="Không thể kết bạn/theo dõi Bot Giá Vàng.")
    try:
        user = await user_collection.find_one(
            {"username": target},
            {"username": 1, "display_name": 1, "avatar_url": 1, "bio": 1, "_id": 0},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải tài khoản.") from exc
    if not user:
        raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
    return user


@app.post("/api/friends/request", status_code=201)
async def send_friend_request_by_username(
    data: FriendTargetSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    """Gửi lời mời kết bạn theo tên tài khoản (từ trang cá nhân/gợi ý)."""
    target = await _require_target_user(username, data.username)
    existing = await _friend_pair(username, data.username)
    if existing:
        if existing.get("status") == "accepted":
            raise HTTPException(status_code=409, detail="Hai bạn đã là bạn bè.")
        if existing.get("recipient") == username:
            raise HTTPException(
                status_code=409,
                detail="Người này đã gửi lời mời kết bạn cho bạn. Hãy chấp nhận nhé!",
            )
        raise HTTPException(status_code=409, detail="Bạn đã gửi lời mời kết bạn trước đó.")
    try:
        result = await friend_request_collection.insert_one({
            "sender": username,
            "recipient": data.username,
            "status": "pending",
            "created_at": datetime.datetime.now(datetime.timezone.utc),
        })
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Lời mời kết bạn đã được gửi trước đó.") from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể gửi lời mời kết bạn.") from exc
    my_name = await display_name_of(username)
    await _notify_social(
        data.username,
        {"type": "friend_request_new", "username": username,
         "request_id": str(result.inserted_id)},
        f"{my_name} đã gửi cho bạn lời mời kết bạn",
    )
    return {"status": "ok", "username": data.username,
            "relationship": await relationship_status(username, data.username)}


@app.delete("/api/friends/request/{target_username}")
async def cancel_friend_request(
    target_username: str,
    username: Annotated[str, Depends(get_current_username)],
):
    """Hủy lời mời kết bạn mình đã gửi (chưa được chấp nhận)."""
    try:
        result = await friend_request_collection.delete_one({
            "sender": username, "recipient": target_username, "status": "pending",
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể hủy lời mời.") from exc
    if not getattr(result, "deleted_count", 0):
        raise HTTPException(status_code=404, detail="Không có lời mời đang chờ để hủy.")
    await manager.send_to_user_anywhere(
        target_username, {"type": "friend_request_cancelled", "username": username}
    )
    return {"status": "ok",
            "relationship": await relationship_status(username, target_username)}


@app.delete("/api/friends/{target_username}")
async def unfriend(
    target_username: str,
    username: Annotated[str, Depends(get_current_username)],
):
    """Hủy kết bạn (quan hệ theo dõi, nếu có, giữ nguyên)."""
    try:
        result = await friend_request_collection.delete_one({
            "status": "accepted",
            "$or": [
                {"sender": username, "recipient": target_username},
                {"sender": target_username, "recipient": username},
            ],
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể hủy kết bạn.") from exc
    if not getattr(result, "deleted_count", 0):
        raise HTTPException(status_code=404, detail="Hai bạn chưa phải là bạn bè.")
    await manager.send_to_user_anywhere(
        target_username, {"type": "friend_removed", "username": username}
    )
    return {"status": "ok",
            "relationship": await relationship_status(username, target_username)}


@app.post("/api/follow/{target_username}", status_code=201)
async def follow_user(
    target_username: str,
    username: Annotated[str, Depends(get_current_username)],
):
    await _require_target_user(username, target_username)
    try:
        await follow_collection.update_one(
            {"follower": username, "followee": target_username},
            {"$setOnInsert": {
                "follower": username, "followee": target_username,
                "created_at": datetime.datetime.now(datetime.timezone.utc),
            }},
            upsert=True,
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể theo dõi.") from exc
    my_name = await display_name_of(username)
    await _notify_social(
        target_username,
        {"type": "follow_new", "username": username},
        f"{my_name} đã bắt đầu theo dõi bạn",
    )
    return {"status": "ok",
            "relationship": await relationship_status(username, target_username)}


@app.delete("/api/follow/{target_username}")
async def unfollow_user(
    target_username: str,
    username: Annotated[str, Depends(get_current_username)],
):
    try:
        await follow_collection.delete_one(
            {"follower": username, "followee": target_username}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể bỏ theo dõi.") from exc
    return {"status": "ok",
            "relationship": await relationship_status(username, target_username)}


@app.get("/api/friends/suggestions")
async def friend_suggestions(
    username: Annotated[str, Depends(get_current_username)],
    limit: Annotated[int, Query(ge=1, le=30)] = 10,
):
    """Gợi ý kết bạn: người chưa kết bạn/chưa có lời mời, ưu tiên người
    đang hoạt động (có bài đăng hoặc story) để cộng đồng sôi nổi hơn."""
    try:
        users = await user_collection.find(
            {"username": {"$nin": [username, GOLD_BOT_USERNAME]}},
            {"username": 1, "display_name": 1, "avatar_url": 1, "bio": 1, "_id": 0},
        ).to_list(length=5000)
        pairs = await friend_request_collection.find({
            "$or": [{"sender": username}, {"recipient": username}],
        }).to_list(length=5000)
        active_posters = set(await feed_post_collection.distinct("username"))
        now = datetime.datetime.now(datetime.timezone.utc)
        active_story = set(await story_collection.distinct(
            "username", {"expires_at": {"$gt": now}}
        ))
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải gợi ý kết bạn.") from exc
    related = {
        doc["recipient"] if doc["sender"] == username else doc["sender"]
        for doc in pairs
    }
    following = await following_usernames(username)
    candidates = [user for user in users if user["username"] not in related]
    candidates.sort(
        key=lambda user: (
            user["username"] not in active_story,
            user["username"] not in active_posters,
            user["username"],
        )
    )
    return [
        {
            "username": user["username"],
            "display_name": user.get("display_name") or user["username"],
            "avatar_url": user.get("avatar_url", ""),
            "bio": user.get("bio", ""),
            "following": user["username"] in following,
            "has_story": user["username"] in active_story,
        }
        for user in candidates[:limit]
    ]


@app.get("/api/admin/users")
async def get_all_users_admin(_: Annotated[str, Depends(require_admin)]):
    try:
        users = await user_collection.find({}, {"password": 0}).sort("created_at", -1).to_list(length=1000)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải danh sách tài khoản.") from exc
    for user in users:
        user["_id"] = str(user["_id"])
        if isinstance(user.get("created_at"), datetime.datetime):
            user["created_at"] = user["created_at"].strftime("%Y-%m-%d %H:%M")
    return users


@app.delete("/api/admin/users/{user_id}")
async def delete_user(user_id: str, _: Annotated[str, Depends(require_admin)]):
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=400, detail="Mã tài khoản không hợp lệ.")
    try:
        result = await user_collection.delete_one({
            "_id": ObjectId(user_id),
            "username": {"$ne": ADMIN_USERNAME},
        })
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xóa tài khoản.") from exc
    if not result.deleted_count:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản hoặc không thể xóa admin.")
    return {"status": "ok", "message": "Đã xóa tài khoản thành công."}


@app.put("/api/admin/users/{user_id}/reset-password")
async def reset_user_password(
    user_id: str,
    data: ResetPasswordSchema,
    _: Annotated[str, Depends(require_admin)],
):
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=400, detail="Mã tài khoản không hợp lệ.")
    try:
        result = await user_collection.update_one(
            {"_id": ObjectId(user_id)},
            {"$set": {"password": hash_password(data.new_password)}},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể đổi mật khẩu.") from exc
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    return {"status": "ok", "message": "Đã đổi mật khẩu thành công."}


class ConnectionManager:
    def __init__(self):
        self.rooms: dict[str, dict[str, set[WebSocket]]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, room: str, username: str, websocket: WebSocket):
        await websocket.accept(subprotocol="chat")
        async with self._lock:
            self.rooms.setdefault(room, {}).setdefault(username, set()).add(websocket)

    async def disconnect(self, room: str, username: str, websocket: WebSocket) -> bool:
        async with self._lock:
            room_users = self.rooms.get(room)
            if not room_users:
                return False
            connections = room_users.get(username)
            if not connections:
                return False
            connections.discard(websocket)
            if connections:
                return False
            del room_users[username]
            if not room_users:
                del self.rooms[room]
            return True

    async def broadcast_to_room(self, room: str, message_data: dict):
        async with self._lock:
            connections = [
                (username, connection)
                for username, user_connections in self.rooms.get(room, {}).items()
                for connection in user_connections
            ]
        for username, connection in connections:
            try:
                await connection.send_json(message_data)
            except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                await self.disconnect(room, username, connection)

    async def broadcast_to_all(self, message_data: dict):
        """Phát một sự kiện nhẹ tới mọi kết nối đang online ở bất kỳ phòng nào.

        Dùng cho toast tín hiệu vàng: người đang ở phòng khác vẫn biết
        Bot Giá Vàng vừa đăng tin mới trong gold-signals.
        """
        async with self._lock:
            connections = [
                (room, username, connection)
                for room, room_users in self.rooms.items()
                for username, user_connections in room_users.items()
                for connection in user_connections
            ]
        for room, username, connection in connections:
            try:
                await connection.send_json(message_data)
            except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                await self.disconnect(room, username, connection)

    async def broadcast_to_inboxes(self, message_data: dict, exclude_username: str = ""):
        """Phát sự kiện nhẹ tới kênh inbox của mọi người đang online.

        Dùng cho story mới: thanh story của người khác cập nhật ngay mà
        không cần đang mở đúng cuộc trò chuyện nào. Chỉ gửi qua inbox
        (mỗi người một kết nối) để tránh trùng lặp qua các phòng chat.
        """
        async with self._lock:
            connections = [
                (room, username, connection)
                for room, room_users in self.rooms.items()
                if room.startswith("inbox_")
                for username, user_connections in room_users.items()
                if username != exclude_username
                for connection in user_connections
            ]
        for room, username, connection in connections:
            try:
                await connection.send_json(message_data)
            except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                await self.disconnect(room, username, connection)

    async def send_to_user_anywhere(self, username: str, message_data: dict) -> bool:
        """Gửi tới mọi kết nối của một người dùng ở bất kỳ phòng nào.

        Dùng cho lời mời gọi: người nhận thường không mở sẵn đúng cuộc
        trò chuyện, nếu chỉ broadcast trong phòng thì họ không bao giờ
        thấy cuộc gọi đến.
        """
        async with self._lock:
            connections = [
                (room, connection)
                for room, room_users in self.rooms.items()
                for connection in room_users.get(username, set())
            ]
        sent = False
        for room, connection in connections:
            try:
                await connection.send_json(message_data)
                sent = True
            except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                await self.disconnect(room, username, connection)
        return sent

    async def online_users(self, room: str) -> list[str]:
        async with self._lock:
            return list(self.rooms.get(room, {}))

    async def is_user_in_room(self, room: str, username: str) -> bool:
        """Người dùng có đang mở đúng phòng này không (để khỏi báo đẩy trùng)."""
        async with self._lock:
            return bool(self.rooms.get(room, {}).get(username))

    async def is_user_online(self, username: str) -> bool:
        async with self._lock:
            return any(username in room_users for room_users in self.rooms.values())

    async def send_to_user_in_room(self, room: str, username: str, message_data: dict) -> bool:
        async with self._lock:
            connections = list(self.rooms.get(room, {}).get(username, set()))
        if not connections:
            return False
        sent = False
        for connection in connections:
            try:
                await connection.send_json(message_data)
                sent = True
            except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                await self.disconnect(room, username, connection)
        return sent


manager = ConnectionManager()
MAX_CALL_PARTICIPANTS = 4
# Khớp CALL_RING_TIMEOUT_MS ở frontend: lời mời chỉ còn giá trị trong
# khoảng người gọi còn đang chờ bắt máy.
CALL_INVITE_TTL_SECONDS = 45


class WebRTCCallManager:
    def __init__(self):
        self.sessions: dict[tuple[str, str], dict] = {}
        # Lời mời đang chờ theo (room, call_id): người nhận có thể đang
        # mất mạng/đang kết nối lại đúng lúc được gọi, hoặc hoàn toàn
        # offline. Giữ lại tối đa CALL_INVITE_TTL_SECONDS để gửi lại khi
        # kênh inbox của họ mở, thay vì mất cuộc gọi hẳn.
        self.pending_invites: dict[tuple[str, str], dict] = {}
        self._lock = asyncio.Lock()

    def _prune_pending_locked(self, now: float):
        for key, invite in list(self.pending_invites.items()):
            if invite["expires_at"] <= now or key not in self.sessions:
                del self.pending_invites[key]

    def _clear_pending_locked(
        self, room: str, call_id: str, username: str | None = None
    ) -> set[str]:
        """Xóa pending của một người nhận, hoặc của mọi người nhận.

        Trả về tập người nhận vừa bị xóa để endpoint báo hủy nếu cần.
        """
        key = (room, call_id)
        invite = self.pending_invites.get(key)
        if not invite:
            return set()
        if username is None:
            removed = set(invite["recipients"])
            del self.pending_invites[key]
            return removed
        if username not in invite["recipients"]:
            return set()
        invite["recipients"].discard(username)
        if not invite["recipients"]:
            del self.pending_invites[key]
        return {username}

    async def start(self, room: str, call_id: str, initiator: str) -> bool:
        async with self._lock:
            key = (room, call_id)
            if key in self.sessions:
                return False
            self.sessions[key] = {"initiator": initiator, "participants": {initiator}}
            return True

    async def exists(self, room: str, call_id: str) -> bool:
        async with self._lock:
            return (room, call_id) in self.sessions

    async def remember_invite(
        self,
        room: str,
        call_id: str,
        sender: str,
        recipients,
        now: float | None = None,
    ) -> bool:
        """Lưu lời mời đang chờ cho các người nhận đã kiểm chứng."""
        now = time.monotonic() if now is None else now
        async with self._lock:
            self._prune_pending_locked(now)
            session = self.sessions.get((room, call_id))
            if not session:
                return False
            pending_recipients = {
                recipient
                for recipient in recipients
                if isinstance(recipient, str)
                and recipient != sender
                and recipient not in session["participants"]
            }
            if not pending_recipients:
                return False
            self.pending_invites[(room, call_id)] = {
                "sender": sender,
                "recipients": pending_recipients,
                "expires_at": now + CALL_INVITE_TTL_SECONDS,
            }
            return True

    async def pending_invites_for(
        self, username: str, now: float | None = None
    ) -> list[dict]:
        """Lời mời còn hạn của một người nhận, để gửi lại khi inbox mở.

        Chỉ trả cho đúng người nhận đã lưu; lời mời hết hạn hoặc phiên
        gọi đã kết thúc bị loại và không bao giờ gửi lại.
        """
        now = time.monotonic() if now is None else now
        async with self._lock:
            self._prune_pending_locked(now)
            events = []
            for (room, call_id), invite in self.pending_invites.items():
                if username not in invite["recipients"]:
                    continue
                events.append({
                    "type": "call_signal",
                    "action": "invite",
                    "call_id": call_id,
                    "sender": invite["sender"],
                    "room": room,
                    "expires_in_ms": max(
                        0, int((invite["expires_at"] - now) * 1000)
                    ),
                })
            events.sort(key=lambda event: event["expires_in_ms"])
            return events

    async def clear_pending(
        self, room: str, call_id: str, username: str | None = None
    ) -> set[str]:
        async with self._lock:
            return self._clear_pending_locked(room, call_id, username)

    async def join(self, room: str, call_id: str, username: str) -> tuple[bool, list[str]]:
        async with self._lock:
            session = self.sessions.get((room, call_id))
            if not session:
                return False, []
            participants = session["participants"]
            if username not in participants and len(participants) >= MAX_CALL_PARTICIPANTS:
                return False, sorted(participants)
            participants.add(username)
            # Đã bắt máy thì không gửi lại lời mời cho người này nữa.
            self._clear_pending_locked(room, call_id, username)
            return True, sorted(participants)

    async def can_signal(self, room: str, call_id: str, sender: str, target: str) -> bool:
        async with self._lock:
            session = self.sessions.get((room, call_id))
            return bool(
                session
                and sender in session["participants"]
                and target in session["participants"]
                and sender != target
            )

    async def leave(
        self, room: str, call_id: str, username: str
    ) -> tuple[bool, list[str], set[str]]:
        """Rời cuộc gọi; phần tử thứ ba là người đang chờ cần báo hủy.

        Người gọi hủy/rời đi hoặc phiên kết thúc thì mọi lời mời đang
        chờ bị xóa và người nhận đang reo cần được báo để tắt chuông.
        Thành viên khác rời nhóm gọi thì lời mời cho người còn lại vẫn
        còn giá trị.
        """
        async with self._lock:
            key = (room, call_id)
            session = self.sessions.get(key)
            if not session or username not in session["participants"]:
                return False, [], set()
            session["participants"].remove(username)
            participants = sorted(session["participants"])
            notify: set[str] = set()
            if username == session["initiator"] or not participants:
                notify = self._clear_pending_locked(room, call_id)
            else:
                self._clear_pending_locked(room, call_id, username)
            if not participants:
                del self.sessions[key]
            return True, participants, notify

    async def disconnect(
        self, room: str, username: str
    ) -> list[tuple[str, list[str], set[str]]]:
        updates = []
        async with self._lock:
            for key, session in list(self.sessions.items()):
                if key[0] != room or username not in session["participants"]:
                    continue
                session["participants"].remove(username)
                participants = sorted(session["participants"])
                notify: set[str] = set()
                if username == session["initiator"] or not participants:
                    notify = self._clear_pending_locked(key[0], key[1])
                else:
                    self._clear_pending_locked(key[0], key[1], username)
                updates.append((key[1], participants, notify))
                if not participants:
                    del self.sessions[key]
        return updates


call_manager = WebRTCCallManager()


# ============================================================
# THÔNG BÁO ĐẨY WEB PUSH — tin nhắn/cuộc gọi báo ngay cả khi
# đóng tab. Chuẩn VAPID; khóa riêng không bao giờ ra API/log.
# ============================================================

_vapid_cache: dict = {}
_vapid_lock = asyncio.Lock()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    value = value.strip()
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _vapid_keys_from_private(private_key: str) -> tuple[str, str]:
    """(khóa công khai base64url, PEM khóa riêng) từ PEM hoặc raw base64url."""
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid01

    text = private_key.strip().replace("\\n", "\n")
    if "BEGIN" in text:
        vapid = Vapid01.from_pem(text.encode("utf-8"))
    else:
        raw = _b64url_decode(text)
        if len(raw) != 32:
            raise ValueError("VAPID_PRIVATE_KEY không hợp lệ.")
        from cryptography.hazmat.primitives.asymmetric import ec

        vapid = Vapid01(private_key=ec.derive_private_key(
            int.from_bytes(raw, "big"), ec.SECP256R1()
        ))
    public_raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url_encode(public_raw), vapid.private_pem().decode("utf-8")


def _generate_vapid_keys() -> tuple[str, str]:
    from py_vapid import Vapid01

    vapid = Vapid01()
    vapid.generate_keys()
    return _vapid_keys_from_private(vapid.private_pem().decode("utf-8"))


async def get_vapid_keys() -> tuple[str, str]:
    """Khóa VAPID: env trước, chưa có thì sinh một lần lưu MongoDB.

    Trả (public_key_base64url, private_pem). Nhiều tiến trình cùng sinh
    thì insert _id cố định chỉ một thắng, bên thua đọc lại bản đã lưu —
    mọi máy chủ dùng chung một cặp khóa để subscription không hỏng.
    """
    if _vapid_cache.get("public_key"):
        return _vapid_cache["public_key"], _vapid_cache["private_pem"]
    async with _vapid_lock:
        if _vapid_cache.get("public_key"):
            return _vapid_cache["public_key"], _vapid_cache["private_pem"]
        if VAPID_PRIVATE_KEY:
            public_key, private_pem = await asyncio.to_thread(
                _vapid_keys_from_private, VAPID_PRIVATE_KEY
            )
            if VAPID_PUBLIC_KEY:
                # Tôn trọng khóa công khai cấu hình sẵn nếu đúng định dạng.
                try:
                    if len(_b64url_decode(VAPID_PUBLIC_KEY)) == 65:
                        public_key = VAPID_PUBLIC_KEY
                except Exception:
                    logger.warning("VAPID_PUBLIC_KEY không hợp lệ, dùng khóa suy từ khóa riêng.")
        else:
            stored = await push_config_collection.find_one({"_id": "vapid"})
            if stored and stored.get("private_pem") and stored.get("public_key"):
                public_key, private_pem = stored["public_key"], stored["private_pem"]
            else:
                public_key, private_pem = await asyncio.to_thread(_generate_vapid_keys)
                try:
                    await push_config_collection.insert_one({
                        "_id": "vapid",
                        "public_key": public_key,
                        "private_pem": private_pem,
                        "created_at": datetime.datetime.now(datetime.timezone.utc),
                    })
                except DuplicateKeyError:
                    stored = await push_config_collection.find_one({"_id": "vapid"})
                    if stored:
                        public_key, private_pem = stored["public_key"], stored["private_pem"]
        _vapid_cache["public_key"] = public_key
        _vapid_cache["private_pem"] = private_pem
        return public_key, private_pem


def _send_web_push_sync(
    subscription: dict,
    payload_json: str,
    private_pem: str,
    subject: str,
    urgency: str = "normal",
    ttl: int = PUSH_TTL_SECONDS,
) -> int:
    """Gửi một push (đồng bộ, chạy threadpool). Trả HTTP status.

    Tách riêng để test mock được mà không cần push service thật.
    """
    from pywebpush import WebPushException, webpush

    try:
        response = webpush(
            subscription_info={
                "endpoint": subscription["endpoint"],
                "keys": {
                    "auth": subscription["keys"]["auth"],
                    "p256dh": subscription["keys"]["p256dh"],
                },
            },
            data=payload_json,
            vapid_private_key=private_pem,
            vapid_claims={"sub": subject},
            ttl=ttl,
            headers={"Urgency": urgency},
            timeout=10,
        )
        return int(getattr(response, "status_code", 201))
    except WebPushException as exc:
        status = int(getattr(getattr(exc, "response", None), "status_code", 0) or 0)
        if status:
            return status
        raise


async def send_push_to_user(
    username: str,
    title: str,
    body: str,
    *,
    url: str = "/",
    tag: str = "karatchat",
    kind: str = "message",
    urgency: str = "normal",
    ttl: int = PUSH_TTL_SECONDS,
) -> int:
    """Đẩy thông báo tới mọi thiết bị của một người. Không bao giờ ném lỗi.

    Subscription hết hạn (404/410) bị xóa ngay. Trả số thiết bị gửi được.
    """
    try:
        subscriptions = await push_subscription_collection.find(
            {"username": username}
        ).to_list(length=MAX_PUSH_SUBSCRIPTIONS_PER_USER)
        if not subscriptions:
            return 0
        _, private_pem = await get_vapid_keys()
    except Exception:
        logger.warning("Không chuẩn bị được thông báo đẩy cho %s.", username, exc_info=True)
        return 0
    payload_json = json.dumps(
        {"title": title, "body": body, "url": url, "tag": tag, "kind": kind},
        ensure_ascii=False,
    )

    async def deliver(subscription: dict) -> bool:
        try:
            status = await asyncio.to_thread(
                _send_web_push_sync,
                subscription, payload_json, private_pem, VAPID_SUBJECT, urgency, ttl,
            )
        except Exception:
            logger.warning("Gửi thông báo đẩy thất bại cho %s.", username, exc_info=True)
            return False
        if status in {404, 410}:
            # Thiết bị đã hủy đăng ký/hết hạn: dọn để lần sau khỏi gửi.
            try:
                await push_subscription_collection.delete_one(
                    {"username": username, "endpoint": subscription["endpoint"]}
                )
            except Exception:
                logger.warning("Không dọn được subscription hỏng của %s.", username)
            return False
        return 200 <= status < 300

    results = await asyncio.gather(
        *(deliver(subscription) for subscription in subscriptions),
        return_exceptions=True,
    )
    return sum(1 for result in results if result is True)


def schedule_push(coro) -> None:
    """Chạy gửi push nền: lỗi push không bao giờ làm hỏng luồng chính."""
    async def runner():
        try:
            await coro
        except Exception:
            logger.warning("Tác vụ thông báo đẩy nền thất bại.", exc_info=True)

    try:
        asyncio.get_running_loop().create_task(runner())
    except RuntimeError:
        coro.close()


async def display_name_of(username: str) -> str:
    try:
        user = await user_collection.find_one(
            {"username": username}, {"display_name": 1, "_id": 0}
        )
    except Exception:
        user = None
    return (user or {}).get("display_name") or username


def push_snippet(content: str, limit: int = 120) -> str:
    """Trích đoạn ngắn cho thông báo; tệp/ảnh không lộ đường dẫn."""
    text = (content or "").strip()
    if text.startswith("/uploads/"):
        lowered = text.lower()
        if lowered.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
            return "📷 Đã gửi một ảnh"
        if lowered.endswith((".mp4", ".webm")):
            return "🎬 Đã gửi một video"
        if lowered.endswith((".mp3", ".ogg", ".wav", ".m4a")):
            return "🎤 Đã gửi một tin nhắn thoại"
        return "📎 Đã gửi một tệp"
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


async def room_push_recipients(room: str, sender: str) -> list[str]:
    """Người nhận push của một phòng chat (không gồm người gửi/bot)."""
    if room == GOLD_SIGNALS_ROOM or room.startswith("inbox_"):
        # Phòng công khai đông người: không đẩy để tránh spam toàn hệ thống.
        return []
    if room.startswith("group_"):
        try:
            group = await database["groups"].find_one({"_id": room}, {"members": 1})
        except PyMongoError:
            return []
        return [
            member for member in (group or {}).get("members", [])
            if isinstance(member, str) and member != sender
        ]
    if room.startswith("chat_"):
        # chat_<a>_<b> với a,b đã sắp xếp; username không chứa khoảng trắng
        # nhưng có thể chứa dấu chấm/gạch — tách theo người gửi đã biết.
        rest = room[len("chat_"):]
        for candidate in (f"{sender}_", f"_{sender}"):
            if rest.startswith(candidate):
                return [rest[len(candidate):]]
            if rest.endswith(candidate):
                return [rest[: -len(candidate)]]
    return []


async def push_new_chat_message(room: str, sender: str, content: str) -> None:
    """Báo đẩy tin nhắn mới cho người không đang mở đúng cuộc trò chuyện."""
    recipients = await room_push_recipients(room, sender)
    if not recipients:
        return
    sender_name = await display_name_of(sender)
    body = push_snippet(content)
    if room.startswith("group_"):
        try:
            group = await database["groups"].find_one({"_id": room}, {"name": 1})
        except PyMongoError:
            group = None
        group_name = (group or {}).get("name") or "Nhóm chat"
        title = f"{sender_name} · {group_name}"
    else:
        title = sender_name
    for recipient in recipients:
        if await manager.is_user_in_room(room, recipient):
            continue  # Đang xem đúng cuộc trò chuyện: không báo trùng.
        await send_push_to_user(
            recipient, title, body,
            url=f"/?open=chat&room={urllib.parse.quote(room)}",
            tag=f"chat-{room}", kind="message",
        )


async def push_call_invite(room: str, caller: str, targets) -> None:
    """Báo đẩy cuộc gọi đến, ưu tiên cao, kể cả khi đóng tab."""
    caller_name = await display_name_of(caller)
    for target in targets:
        if target == caller:
            continue
        await send_push_to_user(
            target,
            "📞 Cuộc gọi đến",
            f"{caller_name} đang gọi cho bạn",
            url=f"/?open=chat&room={urllib.parse.quote(room)}",
            tag=f"call-{room}", kind="call",
            urgency="high", ttl=PUSH_CALL_TTL_SECONDS,
        )


@app.get("/api/push/vapid-public-key")
async def get_push_public_key(_: Annotated[str, Depends(get_current_username)]):
    """Khóa công khai VAPID để trình duyệt đăng ký (không chứa khóa riêng)."""
    try:
        public_key, _ = await get_vapid_keys()
    except Exception as exc:
        logger.warning("Không lấy được khóa VAPID.", exc_info=True)
        raise HTTPException(
            status_code=503, detail="Thông báo đẩy chưa sẵn sàng trên máy chủ."
        ) from exc
    return {"public_key": public_key}


@app.post("/api/push/subscriptions", status_code=201)
async def register_push_subscription(
    data: PushSubscriptionSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    """Đăng ký thiết bị nhận thông báo cho tài khoản hiện tại (chống trùng)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        # Cùng một trình duyệt đổi tài khoản: endpoint thuộc về người mới,
        # không để tài khoản cũ còn nhận thông báo trên máy này.
        await push_subscription_collection.delete_many(
            {"endpoint": data.endpoint, "username": {"$ne": username}}
        )
        await push_subscription_collection.update_one(
            {"username": username, "endpoint": data.endpoint},
            {
                "$set": {
                    "keys": {"auth": data.keys.auth, "p256dh": data.keys.p256dh},
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        total = await push_subscription_collection.count_documents({"username": username})
        if total > MAX_PUSH_SUBSCRIPTIONS_PER_USER:
            oldest = await push_subscription_collection.find(
                {"username": username}
            ).sort("updated_at", 1).to_list(length=total - MAX_PUSH_SUBSCRIPTIONS_PER_USER)
            for stale in oldest:
                await push_subscription_collection.delete_one({"_id": stale["_id"]})
    except PyMongoError as exc:
        raise HTTPException(
            status_code=503, detail="Không thể đăng ký thông báo đẩy."
        ) from exc
    return {"status": "ok"}


@app.delete("/api/push/subscriptions")
async def unregister_push_subscription(
    data: PushUnsubscribeSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    """Hủy đăng ký thông báo của thiết bị này cho tài khoản hiện tại."""
    try:
        await push_subscription_collection.delete_one(
            {"username": username, "endpoint": data.endpoint}
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=503, detail="Không thể hủy đăng ký thông báo đẩy."
        ) from exc
    return {"status": "ok"}



class TetrisMatchManager:
    def __init__(self):
        self.waiting: list[tuple[str, WebSocket]] = []
        self.matches: dict[str, dict] = {}
        self.player_matches: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def join(self, username: str, websocket: WebSocket):
        async with self._lock:
            if username in self.player_matches or any(name == username for name, _ in self.waiting):
                duplicate = True
                opponent = None
                game_id = None
                waiting_players = []
            else:
                duplicate = False
                opponent_index = next(
                    (index for index, (name, _) in enumerate(self.waiting) if name != username),
                    None,
                )
                if opponent_index is None:
                    self.waiting.append((username, websocket))
                    waiting_players = list(self.waiting)
                    opponent = None
                    game_id = None
                else:
                    opponent, opponent_socket = self.waiting.pop(opponent_index)
                    game_id = secrets.token_urlsafe(12)
                    players = {opponent: opponent_socket, username: websocket}
                    self.matches[game_id] = {"players": players, "scores": {opponent: 0, username: 0}}
                    self.player_matches[opponent] = game_id
                    self.player_matches[username] = game_id
                    waiting_players = list(self.waiting)

        if duplicate:
            await websocket.send_json({"type": "error", "message": "Tài khoản này đã vào hàng chờ hoặc đang chơi."})
            await websocket.close(code=4409, reason="Tài khoản đã tham gia trò chơi.")
            return
        if opponent is None:
            await websocket.send_json({"type": "waiting", "players_waiting": len(waiting_players)})
            await self._broadcast_waiting_count(waiting_players)
            return

        await asyncio.gather(
            websocket.send_json({
                "type": "matched",
                "game_id": game_id,
                "opponent": opponent,
                "your_turn": False,
            }),
            next(
                player_socket.send_json({
                    "type": "matched",
                    "game_id": game_id,
                    "opponent": username,
                    "your_turn": True,
                })
                for player_name, player_socket in self.matches[game_id]["players"].items()
                if player_name == opponent
            ),
        )
        await self._broadcast_waiting_count(waiting_players)

    async def update_score(self, username: str, websocket: WebSocket, score: int):
        if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 10_000_000:
            return
        async with self._lock:
            game_id = self.player_matches.get(username)
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                return
            match["scores"][username] = max(score, match["scores"][username])
            opponent = next(name for name in match["players"] if name != username)
            opponent_socket = match["players"][opponent]
        await opponent_socket.send_json({"type": "opponent_score", "score": match["scores"][username]})

    async def finish(self, username: str, websocket: WebSocket, score: int):
        if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 10_000_000:
            await websocket.send_json({"type": "error", "message": "Điểm trò chơi không hợp lệ."})
            return
        async with self._lock:
            game_id = self.player_matches.get(username)
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                return
            match["scores"][username] = max(score, match["scores"][username])
            opponent = next(name for name in match["players"] if name != username)
            opponent_socket = match["players"][opponent]
            winner_score = match["scores"][opponent]
            self.matches.pop(game_id)
            for player in match["players"]:
                self.player_matches.pop(player, None)
            waiting_players = list(self.waiting)
        await asyncio.gather(
            websocket.send_json({"type": "result", "result": "lose", "opponent_score": winner_score}),
            opponent_socket.send_json({"type": "result", "result": "win", "opponent_score": match["scores"][username]}),
            return_exceptions=True,
        )
        for player_socket in match["players"].values():
            try:
                await player_socket.close(code=4000, reason="Ván đấu đã kết thúc.")
            except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
                pass
        await self._broadcast_waiting_count(waiting_players)

    async def leave(self, username: str, websocket: WebSocket):
        async with self._lock:
            waiting_index = next(
                (
                    index for index, (name, waiting_socket) in enumerate(self.waiting)
                    if name == username and waiting_socket is websocket
                ),
                None,
            )
            if waiting_index is not None:
                self.waiting.pop(waiting_index)
                waiting_players = list(self.waiting)
                disconnected_match = None
            else:
                waiting_players = list(self.waiting)
                game_id = self.player_matches.get(username)
                match = self.matches.get(game_id)
                if not match or match["players"].get(username) is not websocket:
                    disconnected_match = None
                else:
                    opponent = next(name for name in match["players"] if name != username)
                    disconnected_match = (match["players"][opponent], match["scores"][opponent])
                    self.matches.pop(game_id)
                    for player in match["players"]:
                        self.player_matches.pop(player, None)

        if disconnected_match:
            opponent_socket, opponent_score = disconnected_match
            try:
                await opponent_socket.send_json({
                    "type": "result",
                    "result": "win",
                    "reason": "opponent_disconnected",
                    "opponent_score": opponent_score,
                })
                await opponent_socket.close(code=4001, reason="Đối thủ đã rời trận.")
            except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
                pass
        await self._broadcast_waiting_count(waiting_players)

    async def _broadcast_waiting_count(self, players: list[tuple[str, WebSocket]]):
        for _, waiting_socket in players:
            try:
                await waiting_socket.send_json({"type": "waiting", "players_waiting": len(players)})
            except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
                logger.debug("Could not update the Tetris waiting queue.")


class QuickGameMatchManager:
    game_names = {"gomoku", "rps", "duel"}

    def __init__(self):
        self.waiting: dict[str, list[tuple[str, WebSocket]]] = {
            name: [] for name in self.game_names
        }
        self.matches: dict[str, dict] = {}
        self.player_matches: dict[tuple[str, str], str] = {}
        self._lock = asyncio.Lock()

    async def join(self, game: str, username: str, websocket: WebSocket):
        async with self._lock:
            queue = self.waiting[game]
            if any(name == username for name, _ in queue) or (game, username) in self.player_matches:
                opponent = None
                game_id = None
                waiting_players = []
                duplicate = True
            else:
                duplicate = False
                if not queue:
                    queue.append((username, websocket))
                    waiting_players = list(queue)
                    opponent = None
                    game_id = None
                else:
                    opponent, opponent_socket = queue.pop(0)
                    game_id = secrets.token_urlsafe(12)
                    players = [opponent, username]
                    match = {
                        "game": game,
                        "players": {opponent: opponent_socket, username: websocket},
                        "turn": opponent,
                        "wins": {opponent: 0, username: 0},
                        "round": 1,
                    }
                    if game == "gomoku":
                        match["board"] = [[None] * 15 for _ in range(15)]
                    elif game == "rps":
                        match["choices"] = {}
                    else:
                        match["ready"] = set()
                        match["signal"] = False
                        match["duel_task"] = None
                    self.matches[game_id] = match
                    for player in players:
                        self.player_matches[(game, player)] = game_id
                    waiting_players = list(queue)

        if duplicate:
            await self._send(websocket, {"type": "error", "message": "Tài khoản này đã vào hàng chờ hoặc đang chơi trò này."})
            await self._close(websocket, 4409, "Tài khoản đã tham gia trò chơi.")
            return
        if opponent is None:
            await self._send(websocket, {"type": "waiting", "players_waiting": len(waiting_players)})
            await self._broadcast_waiting(game, waiting_players)
            return

        for player, player_socket in self.matches[game_id]["players"].items():
            event = {
                "type": "matched",
                "game_id": game_id,
                "opponent": username if player == opponent else opponent,
                "your_turn": player == opponent,
            }
            if game == "gomoku":
                event["mark"] = "X" if player == opponent else "O"
            await self._send(player_socket, event)
        if game == "rps":
            await self._broadcast_match(game_id, {"type": "round_started", "round": 1})
        elif game == "duel":
            await self._broadcast_match(game_id, {"type": "ready_required", "round": 1})
        await self._broadcast_waiting(game, waiting_players)

    async def handle(self, game: str, username: str, websocket: WebSocket, event: dict):
        game_id = self.player_matches.get((game, username))
        if game_id is None:
            return
        if game == "gomoku" and event.get("type") == "move":
            await self._move_gomoku(game_id, username, websocket, event)
        elif game == "rps" and event.get("type") == "choice":
            await self._choose_rps(game_id, username, websocket, event.get("choice"))
        elif game == "duel":
            if event.get("type") == "ready":
                await self._ready_duel(game_id, username, websocket)
            elif event.get("type") == "react":
                await self._react_duel(game_id, username, websocket)
            else:
                await self._send(websocket, {"type": "error", "message": "Sự kiện trò chơi không hợp lệ."})
        else:
            await self._send(websocket, {"type": "error", "message": "Sự kiện trò chơi không hợp lệ."})

    async def _move_gomoku(self, game_id: str, username: str, websocket: WebSocket, event: dict):
        row, column = event.get("row"), event.get("column")
        async with self._lock:
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                return
            if username != match["turn"]:
                error = "Chưa đến lượt của bạn."
                updates = []
                ended = False
            elif (
                not isinstance(row, int) or isinstance(row, bool) or not 0 <= row < 15
                or not isinstance(column, int) or isinstance(column, bool) or not 0 <= column < 15
            ):
                error = "Nước đi không hợp lệ."
                updates = []
                ended = False
            elif match["board"][row][column] is not None:
                error = "Ô này đã có quân."
                updates = []
                ended = False
            else:
                error = ""
                mark = "X" if username == next(iter(match["players"])) else "O"
                match["board"][row][column] = mark
                winner = self._gomoku_winner(match["board"], row, column)
                draw = not winner and all(cell is not None for board_row in match["board"] for cell in board_row)
                move_event = {"type": "move", "row": row, "column": column, "mark": mark, "username": username}
                if winner or draw:
                    updates = [(player, move_event) for player in match["players"]]
                    result = self._remove_match(game_id, match)
                    updates.extend(
                        (player, {
                            "type": "result",
                            "result": "draw" if draw else ("win" if player == username else "lose"),
                            "reason": "draw" if draw else "five_in_a_row",
                        })
                        for player in match["players"]
                    )
                    ended = True
                else:
                    match["turn"] = next(player for player in match["players"] if player != username)
                    updates = [(player, move_event) for player in match["players"]]
                    updates.extend(
                        (player, {"type": "turn", "your_turn": player == match["turn"]})
                        for player in match["players"]
                    )
                    ended = False
        if error:
            await self._send(websocket, {"type": "error", "message": error})
            return
        for player, update in updates:
            await self._send(result["players"][player] if ended else match["players"][player], update)
        if ended:
            await self._close_match(result, 4000, "Ván cờ đã kết thúc.")

    @staticmethod
    def _gomoku_winner(board: list[list[str | None]], row: int, column: int) -> bool:
        mark = board[row][column]
        for row_step, column_step in ((0, 1), (1, 0), (1, 1), (1, -1)):
            count = 1
            for direction in (-1, 1):
                next_row, next_column = row + row_step * direction, column + column_step * direction
                while (
                    0 <= next_row < 15 and 0 <= next_column < 15
                    and board[next_row][next_column] == mark
                ):
                    count += 1
                    next_row += row_step * direction
                    next_column += column_step * direction
            if count >= 5:
                return True
        return False

    async def _choose_rps(self, game_id: str, username: str, websocket: WebSocket, choice: str):
        if choice not in {"rock", "paper", "scissors"}:
            await self._send(websocket, {"type": "error", "message": "Nước đi không hợp lệ."})
            return
        async with self._lock:
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                return
            if username in match["choices"]:
                return
            match["choices"][username] = choice
            if len(match["choices"]) < 2:
                updates = [(username, websocket, {"type": "waiting_choice"})]
                result = None
            else:
                first, second = match["players"]
                choices = dict(match["choices"])
                if choices[first] == choices[second]:
                    winner = None
                elif (choices[first], choices[second]) in {
                    ("rock", "scissors"), ("scissors", "paper"), ("paper", "rock"),
                }:
                    winner = first
                else:
                    winner = second
                if winner:
                    match["wins"][winner] += 1
                updates = [
                    (
                        player,
                        match["players"][player],
                        {
                            "type": "round_result",
                            "round": match["round"],
                            "your_choice": choices[player],
                            "opponent_choice": choices[next(name for name in match["players"] if name != player)],
                            "round_winner": winner,
                            "your_round_wins": match["wins"][player],
                            "opponent_round_wins": match["wins"][next(name for name in match["players"] if name != player)],
                        },
                    )
                    for player in match["players"]
                ]
                if any(round_wins == 2 for round_wins in match["wins"].values()):
                    finished = self._remove_match(game_id, match)
                    updates.extend(
                        (
                            player,
                            finished["players"][player],
                            {
                                "type": "result",
                                "result": "win" if match["wins"][player] == 2 else "lose",
                                "reason": "best_of_three",
                            },
                        )
                        for player in match["players"]
                    )
                    result = finished
                else:
                    match["choices"] = {}
                    match["round"] += 1
                    updates.extend(
                        (player, match["players"][player], {"type": "round_started", "round": match["round"]})
                        for player in match["players"]
                    )
                    result = None
        for _, target, update in updates:
            await self._send(target, update)
        if result:
            await self._close_match(result, 4000, "Ván đấu đã kết thúc.")

    async def _ready_duel(self, game_id: str, username: str, websocket: WebSocket):
        async with self._lock:
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                return
            match["ready"].add(username)
            players = list(match["players"].items())
            ready_count = len(match["ready"])
            if ready_count == 2:
                if match["duel_task"] is None or match["duel_task"].done():
                    match["signal"] = False
                    match["duel_task"] = asyncio.create_task(self._start_duel_round(game_id))
                updates = [(player_socket, {"type": "countdown", "round": match["round"]}) for _, player_socket in players]
            else:
                updates = [(websocket, {"type": "waiting_ready"})]
        for target, update in updates:
            await self._send(target, update)

    async def _start_duel_round(self, game_id: str):
        await asyncio.sleep(secrets.randbelow(21) / 10 + 1.5)
        async with self._lock:
            match = self.matches.get(game_id)
            if not match or len(match["ready"]) != 2:
                return
            match["signal"] = True
            players = list(match["players"].values())
            round_number = match["round"]
        await asyncio.gather(*(
            self._send(player_socket, {"type": "signal", "round": round_number})
            for player_socket in players
        ))

    async def _react_duel(self, game_id: str, username: str, websocket: WebSocket):
        async with self._lock:
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                return
            if username not in match["ready"]:
                update = {"type": "error", "message": "Nhấn Sẵn sàng trước khi phản xạ."}
                updates = [(websocket, update)]
                finished = None
            elif not match["signal"]:
                winner = next(player for player in match["players"] if player != username)
                updates, finished = self._resolve_duel_round(game_id, match, winner, "false_start")
            else:
                updates, finished = self._resolve_duel_round(game_id, match, username, "reaction")
        for target, update in updates:
            await self._send(target, update)
        if finished:
            await self._close_match(finished, 4000, "Trận đấu đã kết thúc.")

    def _resolve_duel_round(self, game_id: str, match: dict, winner: str, reason: str):
        match["signal"] = False
        match["wins"][winner] += 1
        updates = [
            (
                player_socket,
                {
                    "type": "round_result",
                    "round": match["round"],
                    "winner": winner,
                    "reason": reason,
                    "your_round_wins": match["wins"][player],
                    "opponent_round_wins": match["wins"][next(name for name in match["players"] if name != player)],
                },
            )
            for player, player_socket in match["players"].items()
        ]
        if match["wins"][winner] == 2:
            finished = self._remove_match(game_id, match)
            updates.extend(
                (
                    finished["players"][player],
                    {"type": "result", "result": "win" if player == winner else "lose", "reason": reason},
                )
                for player in match["players"]
            )
            return updates, finished
        match["round"] += 1
        match["ready"].clear()
        updates.extend(
            (player_socket, {"type": "ready_required", "round": match["round"]})
            for player_socket in match["players"].values()
        )
        return updates, None

    async def leave(self, game: str, username: str, websocket: WebSocket):
        async with self._lock:
            queue = self.waiting[game]
            queue[:] = [
                (name, waiting_socket)
                for name, waiting_socket in queue
                if not (name == username and waiting_socket is websocket)
            ]
            game_id = self.player_matches.get((game, username))
            match = self.matches.get(game_id)
            if not match or match["players"].get(username) is not websocket:
                finished = None
                waiting_players = list(queue)
            else:
                opponent = next(player for player in match["players"] if player != username)
                finished = self._remove_match(game_id, match)
                task = finished.get("duel_task")
                if task and not task.done():
                    task.cancel()
                waiting_players = list(queue)
        if finished:
            await self._send(
                finished["players"][opponent],
                {"type": "result", "result": "win", "reason": "opponent_disconnected"},
            )
            await self._close(finished["players"][opponent], 4001, "Đối thủ đã rời trận.")
        await self._broadcast_waiting(game, waiting_players)

    def _remove_match(self, game_id: str, match: dict) -> dict:
        self.matches.pop(game_id, None)
        for player in match["players"]:
            self.player_matches.pop((match["game"], player), None)
        return match

    async def _broadcast_match(self, game_id: str, event: dict):
        match = self.matches.get(game_id)
        if match:
            await asyncio.gather(*(
                self._send(player_socket, event)
                for player_socket in match["players"].values()
            ))

    async def _broadcast_waiting(self, game: str, players: list[tuple[str, WebSocket]]):
        await asyncio.gather(*(
            self._send(player_socket, {"type": "waiting", "players_waiting": len(players)})
            for _, player_socket in players
        ))

    async def _close_match(self, match: dict, code: int, reason: str):
        await asyncio.gather(*(
            self._close(player_socket, code, reason)
            for player_socket in match["players"].values()
        ))

    @staticmethod
    async def _send(websocket: WebSocket, event: dict):
        try:
            await websocket.send_json(event)
        except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
            logger.debug("Could not send quick-game event.")

    @staticmethod
    async def _close(websocket: WebSocket, code: int, reason: str):
        try:
            await websocket.close(code=code, reason=reason)
        except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
            logger.debug("Could not close quick-game connection.")


game_manager = TetrisMatchManager()
quick_game_manager = QuickGameMatchManager()


async def record_world_game(game_id: str, players: tuple[str, ...]):
    if len(players) != 2 or players[0] == players[1]:
        logger.error("Skipped world-game recording for invalid match %s.", game_id)
        return
    participants = tuple(sorted(players))
    try:
        await world_game_collection.insert_one({
            "_id": game_id,
            "room": private_room_id(*participants),
            "players": list(participants),
            "completed_at": datetime.datetime.now(datetime.timezone.utc),
        })
    except DuplicateKeyError:
        return
    except PyMongoError:
        logger.exception("Could not record completed quick game %s.", game_id)


@app.websocket("/ws/tetris")
async def tetris_websocket_endpoint(websocket: WebSocket):
    protocols = [
        protocol.strip()
        for protocol in websocket.headers.get("sec-websocket-protocol", "").split(",")
    ]
    token = next(
        (protocol.removeprefix("bearer.") for protocol in protocols if protocol.startswith("bearer.")),
        "",
    )
    try:
        username = decode_access_token(token)
    except HTTPException:
        await websocket.close(code=4401, reason="Vui lòng đăng nhập lại.")
        return
    try:
        if not await user_collection.find_one({"username": username}, {"_id": 1}):
            await websocket.close(code=4401, reason="Tài khoản không còn tồn tại.")
            return
    except PyMongoError:
        logger.exception("Could not validate a Tetris player.")
        await websocket.close(code=1011, reason="Không thể kết nối cơ sở dữ liệu.")
        return

    await websocket.accept(subprotocol="tetris")
    completed_match = None
    try:
        await game_manager.join(username, websocket)
        while True:
            event = await websocket.receive_json()
            if completed_match is None:
                game_id = game_manager.player_matches.get(username)
                match = game_manager.matches.get(game_id)
                if match:
                    completed_match = (game_id, tuple(match["players"]))
            if not isinstance(event, dict):
                await websocket.send_json({"type": "error", "message": "Dữ liệu trò chơi không hợp lệ."})
            elif event.get("type") == "score":
                await game_manager.update_score(username, websocket, event.get("score"))
            elif event.get("type") == "game_over":
                await game_manager.finish(username, websocket, event.get("score"))
            else:
                await websocket.send_json({"type": "error", "message": "Sự kiện trò chơi không được hỗ trợ."})
            if completed_match and completed_match[0] not in game_manager.matches:
                await record_world_game(*completed_match)
                completed_match = None
    except (WebSocketDisconnect, WebSocketDisconnected):
        pass
    except PyMongoError:
        logger.exception("Tetris WebSocket operation failed.")
        try:
            await websocket.close(code=1011, reason="Lỗi xử lý trò chơi.")
        except RuntimeError:
            pass
    finally:
        if completed_match is None:
            game_id = game_manager.player_matches.get(username)
            match = game_manager.matches.get(game_id)
            if match:
                completed_match = (game_id, tuple(match["players"]))
        await game_manager.leave(username, websocket)
        if completed_match and completed_match[0] not in game_manager.matches:
            await record_world_game(*completed_match)


@app.websocket("/ws/games/{game}")
async def quick_game_websocket_endpoint(websocket: WebSocket, game: str):
    if game not in quick_game_manager.game_names:
        await websocket.close(code=4404, reason="Trò chơi không tồn tại.")
        return
    protocols = [
        protocol.strip()
        for protocol in websocket.headers.get("sec-websocket-protocol", "").split(",")
    ]
    token = next(
        (protocol.removeprefix("bearer.") for protocol in protocols if protocol.startswith("bearer.")),
        "",
    )
    try:
        username = decode_access_token(token)
    except HTTPException:
        await websocket.close(code=4401, reason="Vui lòng đăng nhập lại.")
        return
    try:
        if not await user_collection.find_one({"username": username}, {"_id": 1}):
            await websocket.close(code=4401, reason="Tài khoản không còn tồn tại.")
            return
    except PyMongoError:
        logger.exception("Could not validate a quick-game player.")
        await websocket.close(code=1011, reason="Không thể kết nối cơ sở dữ liệu.")
        return

    await websocket.accept(subprotocol="arcade")
    completed_match = None
    try:
        await quick_game_manager.join(game, username, websocket)
        while True:
            event = await websocket.receive_json()
            if not isinstance(event, dict):
                await websocket.send_json({"type": "error", "message": "Dữ liệu trò chơi không hợp lệ."})
                continue
            if completed_match is None:
                game_id = quick_game_manager.player_matches.get((game, username))
                match = quick_game_manager.matches.get(game_id)
                if match:
                    completed_match = (game_id, tuple(match["players"]))
            await quick_game_manager.handle(game, username, websocket, event)
            if completed_match and completed_match[0] not in quick_game_manager.matches:
                await record_world_game(*completed_match)
                completed_match = None
    except (WebSocketDisconnect, WebSocketDisconnected):
        pass
    except PyMongoError:
        logger.exception("Quick-game WebSocket operation failed.")
        try:
            await websocket.close(code=1011, reason="Lỗi xử lý trò chơi.")
        except RuntimeError:
            pass
    finally:
        if completed_match is None:
            game_id = quick_game_manager.player_matches.get((game, username))
            match = quick_game_manager.matches.get(game_id)
            if match:
                completed_match = (game_id, tuple(match["players"]))
        await quick_game_manager.leave(game, username, websocket)
        if completed_match and completed_match[0] not in quick_game_manager.matches:
            await record_world_game(*completed_match)


async def send_socket_error(websocket: WebSocket, message: str):
    await websocket.send_json({"type": "error", "message": message})


@app.websocket("/ws/{room}/{username}")
async def websocket_endpoint(
    websocket: WebSocket,
    room: str,
    username: str,
):
    protocols = [
        protocol.strip()
        for protocol in websocket.headers.get("sec-websocket-protocol", "").split(",")
    ]
    token = next(
        (protocol.removeprefix("bearer.") for protocol in protocols if protocol.startswith("bearer.")),
        "",
    )
    try:
        token_username = decode_access_token(token)
    except HTTPException:
        await websocket.close(code=4401, reason="Vui lòng đăng nhập lại.")
        return
    if not hmac.compare_digest(token_username, username):
        await websocket.close(code=4403, reason="Tài khoản không khớp.")
        return
    try:
        room_access = await is_room_member(room, username)
    except HTTPException as exc:
        await websocket.close(
            code=1011 if exc.status_code == 503 else 4403,
            reason="Không thể xác thực cuộc trò chuyện.",
        )
        return
    if not room_access:
        await websocket.close(code=4403, reason="Bạn không thuộc cuộc trò chuyện này.")
        return
    try:
        if not await user_collection.find_one({"username": username}, {"_id": 1}):
            await websocket.close(code=4401, reason="Tài khoản không còn tồn tại.")
            return
    except PyMongoError:
        logger.exception("Could not validate a WebSocket user.")
        await websocket.close(code=1011, reason="Không thể kết nối cơ sở dữ liệu.")
        return

    await manager.connect(room, username, websocket)
    try:
        if room == f"inbox_{username}":
            # Kênh riêng vừa mở (đăng nhập, kết nối lại sau khi mạng chớp,
            # hoặc online trở lại): gửi lại lời mời gọi còn hạn chưa xử lý
            # cho đúng kết nối này. Không phát định kỳ nên không spam;
            # bản trùng phía frontend tự bỏ qua.
            for invite_event in await call_manager.pending_invites_for(username):
                await websocket.send_json(invite_event)
        for online_username in await manager.online_users(room):
            await manager.broadcast_to_room(
                room, {"type": "presence", "username": online_username, "online": True}
            )
        while True:
            data = await websocket.receive_json()
            if not isinstance(data, dict):
                await send_socket_error(websocket, "Dữ liệu gửi lên không hợp lệ.")
                continue
            msg_type = data.get("type", "chat")

            if msg_type == "ping":
                # Heartbeat: client gửi định kỳ để giữ kết nối và phát hiện
                # kết nối chết lặng (half-open) sớm hơn TCP timeout.
                try:
                    await websocket.send_json({"type": "pong"})
                except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                    break
            elif msg_type == "typing":
                is_typing = data.get("is_typing")
                if not isinstance(is_typing, bool):
                    await send_socket_error(websocket, "Trạng thái đang nhập không hợp lệ.")
                    continue
                await manager.broadcast_to_room(room, {
                    "type": "typing",
                    "username": username,
                    "is_typing": is_typing,
                })
            elif msg_type == "pin_message":
                message_id = data.get("message_id")
                pinned = data.get("pinned")
                if not isinstance(message_id, str) or not ObjectId.is_valid(message_id):
                    await send_socket_error(websocket, "Mã tin nhắn không hợp lệ.")
                    continue
                if not isinstance(pinned, bool):
                    await send_socket_error(websocket, "Trạng thái ghim không hợp lệ.")
                    continue
                pin_query = {
                    "_id": ObjectId(message_id),
                    "room": room,
                    "is_deleted": {"$ne": True},
                }
                result = await message_collection.update_one(
                    pin_query, {"$set": {"is_pinned": pinned, "pinned_by": username}}
                )
                if not result.matched_count:
                    await send_socket_error(websocket, "Tin nhắn không còn khả dụng để ghim.")
                    continue
                await manager.broadcast_to_room(room, {
                    "type": "pin_update",
                    "_id": message_id,
                    "is_pinned": pinned,
                    "pinned_by": username,
                })
            elif msg_type == "chat":
                content = data.get("content")
                if not isinstance(content, str) or not content.strip() or len(content) > 2000:
                    await send_socket_error(websocket, "Tin nhắn phải có từ 1 đến 2000 ký tự.")
                    continue
                if not await allow_chat_message(room, username):
                    await send_socket_error(websocket, "Bạn gửi tin quá nhanh. Vui lòng chờ vài giây.")
                    continue
                reply_to = None
                reply_to_id = data.get("reply_to")
                if reply_to_id is not None:
                    if not isinstance(reply_to_id, str) or not ObjectId.is_valid(reply_to_id):
                        await send_socket_error(websocket, "Tin nhắn được trả lời không hợp lệ.")
                        continue
                    parent_message = await message_collection.find_one({
                        "_id": ObjectId(reply_to_id),
                        "room": room,
                        "is_deleted": {"$ne": True},
                    })
                    if not parent_message:
                        await send_socket_error(websocket, "Tin nhắn gốc không còn khả dụng.")
                        continue
                    reply_to = {
                        "id": str(parent_message["_id"]),
                        "sender": parent_message.get("sender", ""),
                        "content": parent_message.get("content", "")[:240],
                    }
                message = {
                    "type": "chat",
                    "room": room,
                    "sender": username,
                    "content": content.strip(),
                    "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M"),
                    "created_at": datetime.datetime.now(datetime.timezone.utc),
                    "is_edited": False,
                    "is_deleted": False,
                    "is_pinned": False,
                    "delivered_to": [],
                    "read_by": {},
                }
                mentions = extract_mentions(content)
                if mentions:
                    message["mentions"] = mentions
                if reply_to:
                    message["reply_to"] = reply_to
                result = await message_collection.insert_one(message)
                message["_id"] = str(result.inserted_id)
                message["created_at"] = message["created_at"].isoformat()
                await manager.broadcast_to_room(room, message)
                # Báo đẩy cho người không đang mở đúng cuộc trò chuyện
                # (đóng tab/offline vẫn nhận); chạy nền, không chặn chat.
                schedule_push(push_new_chat_message(room, username, message["content"]))
            elif msg_type == "message_delivered":
                message_id = data.get("message_id")
                if not isinstance(message_id, str) or not ObjectId.is_valid(message_id):
                    await send_socket_error(websocket, "Mã tin nhắn không hợp lệ.")
                    continue
                message_query = {
                    "_id": ObjectId(message_id),
                    "room": room,
                    "sender": {"$ne": username},
                    "is_deleted": {"$ne": True},
                }
                message = await message_collection.find_one(message_query, {"_id": 1})
                if not message:
                    continue
                await message_collection.update_one(
                    message_query,
                    {"$addToSet": {"delivered_to": username}},
                )
                updated_message = await message_collection.find_one(
                    {"_id": ObjectId(message_id), "room": room},
                    {"delivered_to": 1},
                )
                delivered_to = updated_message.get("delivered_to", []) if updated_message else []
                await manager.broadcast_to_room(room, {
                    "type": "delivery_receipt",
                    "message_id": message_id,
                    "recipient": username,
                    "delivered_to": delivered_to,
                })
            elif msg_type == "reaction":
                message_id = data.get("message_id")
                emoji = data.get("emoji")
                if not isinstance(message_id, str) or not ObjectId.is_valid(message_id):
                    await send_socket_error(websocket, "Mã tin nhắn không hợp lệ.")
                    continue
                if not isinstance(emoji, str) or emoji not in MESSAGE_REACTIONS:
                    await send_socket_error(websocket, "Cảm xúc không được hỗ trợ.")
                    continue

                message_query = {
                    "_id": ObjectId(message_id),
                    "room": room,
                    "is_deleted": {"$ne": True},
                }
                message = await message_collection.find_one(message_query)
                if not message:
                    await send_socket_error(websocket, "Tin nhắn không còn khả dụng để thả cảm xúc.")
                    continue
                reaction_key = hashlib.sha256(username.encode("utf-8")).hexdigest()
                existing_reaction = message.get("reactions", {}).get(reaction_key)
                update = (
                    {"$unset": {f"reactions.{reaction_key}": ""}}
                    if existing_reaction and existing_reaction.get("emoji") == emoji
                    else {
                        "$set": {
                            f"reactions.{reaction_key}": {
                                "username": username,
                                "emoji": emoji,
                            }
                        }
                    }
                )
                result = await message_collection.update_one(message_query, update)
                if not result.matched_count:
                    await send_socket_error(websocket, "Tin nhắn không còn khả dụng để thả cảm xúc.")
                    continue
                updated_message = await message_collection.find_one(message_query, {"reactions": 1})
                if not updated_message:
                    await send_socket_error(websocket, "Tin nhắn không còn khả dụng để thả cảm xúc.")
                    continue
                await manager.broadcast_to_room(room, {
                    "type": "reaction_update",
                    "_id": message_id,
                    "reactions": build_message_reaction_summary(updated_message.get("reactions", {})),
                })
            elif msg_type == "call_signal":
                action = data.get("action")
                call_id = data.get("call_id")
                if (
                    not isinstance(action, str)
                    or action not in {
                        "invite", "join", "reject", "leave",
                        "offer", "answer", "ice",
                    }
                    or not isinstance(call_id, str)
                    or len(call_id) > 36
                ):
                    await send_socket_error(websocket, "Dữ liệu cuộc gọi không hợp lệ.")
                    continue
                try:
                    call_id = str(uuid.UUID(call_id))
                except ValueError:
                    await send_socket_error(websocket, "Mã cuộc gọi không hợp lệ.")
                    continue

                # Người nhận lời mời có thể đang ở phòng khác: client gửi
                # kèm phòng của cuộc gọi để reject/join vẫn tới đúng phiên.
                # Chỉ chấp nhận phòng khác khi phiên gọi thật sự tồn tại ở đó
                # và người gửi thuộc phòng đó (kiểm tra ở từng action).
                call_room = room
                stated_room = data.get("room")
                if (
                    action != "invite"
                    and isinstance(stated_room, str)
                    and stated_room != room
                    and len(stated_room) <= 100
                    and await call_manager.exists(stated_room, call_id)
                    and await is_room_member(stated_room, username)
                ):
                    call_room = stated_room

                if action == "invite":
                    if not await call_manager.start(room, call_id, username):
                        await send_socket_error(websocket, "Cuộc gọi này đã được tạo.")
                        continue
                    # Người nhận đã kiểm chứng: chat riêng theo target khớp
                    # phòng, nhóm theo danh sách thành viên trong DB.
                    invite_targets: set[str] = set()
                    target = data.get("target")
                    if (
                        isinstance(target, str)
                        and re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", target)
                        and target != username
                        and room == "chat_" + "_".join(sorted([username, target]))
                    ):
                        invite_targets.add(target)
                    elif room.startswith("group_"):
                        try:
                            group = await database["groups"].find_one(
                                {"_id": room}, {"members": 1}
                            )
                        except PyMongoError:
                            group = None
                        for member in (group or {}).get("members", []):
                            if isinstance(member, str) and member != username:
                                invite_targets.add(member)
                    # Giữ lời mời đang chờ trước khi phát: người nhận mất
                    # mạng đúng lúc này (hoặc đang offline) sẽ nhận lại
                    # khi kênh inbox của họ mở, trong hạn 45 giây.
                    await call_manager.remember_invite(
                        room, call_id, username, invite_targets
                    )
                    invite_event = {
                        "type": "call_signal",
                        "action": "invite",
                        "call_id": call_id,
                        "sender": username,
                        "room": room,
                        "expires_in_ms": CALL_INVITE_TTL_SECONDS * 1000,
                    }
                    await manager.broadcast_to_room(room, invite_event)
                    # Phát thêm tới người nhận ở bất kỳ phòng nào họ đang mở,
                    # nếu không họ chỉ thấy cuộc gọi khi mở đúng cuộc trò chuyện.
                    for invite_target in invite_targets:
                        await manager.send_to_user_anywhere(
                            invite_target, invite_event
                        )
                    # Đóng tab vẫn phải biết có cuộc gọi: đẩy ưu tiên cao.
                    if invite_targets:
                        schedule_push(push_call_invite(room, username, invite_targets))
                elif action == "join":
                    joined, participants = await call_manager.join(call_room, call_id, username)
                    if not joined:
                        message = (
                            f"Cuộc gọi nhóm đã đủ {MAX_CALL_PARTICIPANTS} người."
                            if participants else "Cuộc gọi không còn hoạt động."
                        )
                        await send_socket_error(websocket, message)
                        continue
                    await manager.broadcast_to_room(call_room, {
                        "type": "call_signal",
                        "action": "join",
                        "call_id": call_id,
                        "sender": username,
                    })
                elif action == "reject":
                    if not await call_manager.exists(call_room, call_id):
                        continue
                    # Đã từ chối thì không gửi lại lời mời cho người này khi
                    # inbox của họ kết nối lại nữa.
                    await call_manager.clear_pending(call_room, call_id, username)
                    await manager.broadcast_to_room(call_room, {
                        "type": "call_signal",
                        "action": "reject",
                        "call_id": call_id,
                        "sender": username,
                    })
                elif action == "leave":
                    left, _, notify_pending = await call_manager.leave(
                        call_room, call_id, username
                    )
                    if left:
                        peer_left_event = {
                            "type": "call_signal",
                            "action": "peer_left",
                            "call_id": call_id,
                            "sender": username,
                        }
                        await manager.broadcast_to_room(call_room, peer_left_event)
                        # Người đang reo ở phòng khác cũng phải tắt chuông
                        # khi người gọi hủy, không chỉ người trong phòng gọi.
                        for pending_user in notify_pending:
                            await manager.send_to_user_anywhere(
                                pending_user, peer_left_event
                            )
                elif action in {"offer", "answer", "ice"}:
                    target = data.get("target")
                    if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", target):
                        await send_socket_error(websocket, "Người nhận tín hiệu cuộc gọi không hợp lệ.")
                        continue
                    if not await call_manager.can_signal(call_room, call_id, username, target):
                        await send_socket_error(websocket, "Người tham gia không thuộc cuộc gọi này.")
                        continue
                    event = {
                        "type": "call_signal",
                        "action": action,
                        "call_id": call_id,
                        "sender": username,
                        "target": target,
                    }
                    if action in {"offer", "answer"}:
                        description = data.get("description")
                        if (
                            not isinstance(description, dict)
                            or description.get("type") != action
                            or not isinstance(description.get("sdp"), str)
                            or len(description["sdp"]) > 100_000
                        ):
                            await send_socket_error(websocket, "Mô tả kết nối cuộc gọi không hợp lệ.")
                            continue
                        event["description"] = {
                            "type": action,
                            "sdp": description["sdp"],
                        }
                    else:
                        candidate = data.get("candidate")
                        if (
                            not isinstance(candidate, dict)
                            or not isinstance(candidate.get("candidate"), str)
                            or len(candidate["candidate"]) > 4096
                            or (
                                candidate.get("sdpMid") is not None
                                and (
                                    not isinstance(candidate["sdpMid"], str)
                                    or len(candidate["sdpMid"]) > 256
                                )
                            )
                            or (
                                candidate.get("sdpMLineIndex") is not None
                                and (
                                    isinstance(candidate["sdpMLineIndex"], bool)
                                    or not isinstance(candidate["sdpMLineIndex"], int)
                                    or not 0 <= candidate["sdpMLineIndex"] <= 255
                                )
                            )
                        ):
                            await send_socket_error(websocket, "Tín hiệu mạng cuộc gọi không hợp lệ.")
                            continue
                        event["candidate"] = {
                            "candidate": candidate["candidate"],
                            "sdpMid": candidate.get("sdpMid"),
                            "sdpMLineIndex": candidate.get("sdpMLineIndex"),
                        }
                    if not await manager.send_to_user_in_room(call_room, target, event):
                        # Người nhận có thể vừa chuyển phòng; thử mọi kết nối
                        # của họ trước khi báo ngắt kết nối.
                        if not await manager.send_to_user_anywhere(target, event):
                            await send_socket_error(websocket, "Người tham gia đã ngắt kết nối.")
            elif msg_type == "music_sync":
                action = data.get("action")
                if not isinstance(action, str) or action not in {"invite", "join", "decline", "state", "leave"}:
                    await send_socket_error(websocket, "Thao tác nghe/xem chung không hợp lệ.")
                    continue
                if action == "invite" and not any(
                    online_username != username
                    for online_username in await manager.online_users(room)
                ):
                    await send_socket_error(
                        websocket,
                        "Cần có ít nhất một thành viên đang mở cuộc trò chuyện này để nhận lời mời nghe/xem chung.",
                    )
                    continue
                event = {"type": "music_sync", "action": action, "sender": username}
                if action in {"invite", "state"}:
                    video_id = data.get("video_id")
                    playlist_id = data.get("playlist_id")
                    title = data.get("title", "")
                    position = data.get("position", 0)
                    playback_state = data.get("playback_state")
                    valid_video_id = isinstance(video_id, str) and re.fullmatch(
                        r"[A-Za-z0-9_-]{11}", video_id
                    )
                    valid_playlist_id = isinstance(playlist_id, str) and re.fullmatch(
                        r"[A-Za-z0-9_-]{10,100}", playlist_id
                    )
                    if (
                        not valid_video_id and not valid_playlist_id
                    ) or (
                        video_id not in (None, "") and not valid_video_id
                    ) or (
                        playlist_id not in (None, "") and not valid_playlist_id
                    ):
                        await send_socket_error(websocket, "Video hoặc playlist YouTube không hợp lệ.")
                        continue
                    if not isinstance(title, str) or len(title) > 100:
                        await send_socket_error(websocket, "Tên nội dung nghe/xem chung không hợp lệ.")
                        continue
                    if (
                        isinstance(position, bool)
                        or not isinstance(position, (int, float))
                        or not 0 <= position <= 86400
                        or not isinstance(playback_state, str)
                        or playback_state not in {"playing", "paused", "ended"}
                    ):
                        await send_socket_error(websocket, "Trạng thái phát nội dung không hợp lệ.")
                        continue
                    event.update({
                        "video_id": video_id if valid_video_id else "",
                        "playlist_id": playlist_id if valid_playlist_id else "",
                        "title": title,
                        "position": position,
                        "playback_state": playback_state,
                    })
                await manager.broadcast_to_room(room, event)
            elif msg_type in {"edit_message", "delete_message"}:
                message_id = data.get("message_id")
                if not isinstance(message_id, str) or not ObjectId.is_valid(message_id):
                    await send_socket_error(websocket, "Mã tin nhắn không hợp lệ.")
                    continue
                query = {"_id": ObjectId(message_id), "room": room, "sender": username}
                if msg_type == "edit_message":
                    new_content = data.get("new_content")
                    if not isinstance(new_content, str) or not new_content.strip() or len(new_content) > 2000:
                        await send_socket_error(websocket, "Tin nhắn phải có từ 1 đến 2000 ký tự.")
                        continue
                    update = {"$set": {"content": new_content.strip(), "is_edited": True}}
                    event = {"type": msg_type, "_id": message_id, "new_content": new_content.strip()}
                else:
                    update = {"$set": {"content": "Tin nhắn đã được thu hồi", "is_deleted": True, "is_pinned": False}}
                    update["$unset"] = {"reactions": ""}
                    event = {"type": msg_type, "_id": message_id}
                result = await message_collection.update_one(query, update)
                if not result.matched_count:
                    await send_socket_error(websocket, "Không tìm thấy tin nhắn của bạn.")
                    continue
                await manager.broadcast_to_room(room, event)
            else:
                await send_socket_error(websocket, "Loại dữ liệu không được hỗ trợ.")
    except (WebSocketDisconnect, WebSocketDisconnected):
        pass
    except PyMongoError:
        logger.exception("WebSocket database operation failed.")
        try:
            await websocket.close(code=1011, reason="Không thể lưu tin nhắn.")
        except RuntimeError:
            pass
    finally:
        if await manager.disconnect(room, username, websocket):
            for call_id, _, notify_pending in await call_manager.disconnect(
                room, username
            ):
                peer_left_event = {
                    "type": "call_signal",
                    "action": "peer_left",
                    "call_id": call_id,
                    "sender": username,
                }
                try:
                    await manager.broadcast_to_room(room, peer_left_event)
                    # Người gọi mất kết nối: xóa pending (đã làm trong
                    # call_manager.disconnect) và báo người đang reo ở
                    # phòng khác tắt chuông.
                    for pending_user in notify_pending:
                        await manager.send_to_user_anywhere(
                            pending_user, peer_left_event
                        )
                except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
                    logger.debug("Could not broadcast a call update for %s.", username)
            try:
                await manager.broadcast_to_room(
                    room, {"type": "presence", "username": username, "online": False}
                )
            except (RuntimeError, WebSocketDisconnect, WebSocketDisconnected):
                logger.debug("Could not broadcast a presence update for %s.", username)


@app.post("/api/groups")
async def create_group(
    data: GroupCreateSchema,
    current_user: Annotated[str, Depends(get_current_username)],
):
    members = list(dict.fromkeys([*data.members, current_user]))
    if len(members) < 2:
        raise HTTPException(status_code=400, detail="Nhóm phải có ít nhất 2 thành viên.")
    try:
        registered_members = await user_collection.find(
            {"username": {"$in": members}}, {"username": 1, "_id": 0}
        ).to_list(length=50)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xác thực thành viên nhóm.") from exc
    registered_usernames = {user["username"] for user in registered_members}
    if registered_usernames != set(members):
        raise HTTPException(status_code=400, detail="Một hoặc nhiều tài khoản không tồn tại.")

    group_id = f"group_{uuid.uuid4().hex}"
    group_doc = {
        "_id": group_id,
        "name": data.name,
        "created_by": current_user,
        "members": members,
        "created_at": datetime.datetime.now(datetime.timezone.utc),
    }
    try:
        await database["groups"].insert_one(group_doc)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tạo nhóm.") from exc
    return {"id": group_id, "name": data.name, "members": members}


@app.get("/api/groups")
async def get_my_groups(current_user: Annotated[str, Depends(get_current_username)]):
    try:
        cursor = database["groups"].find({"members": current_user}).sort("created_at", -1)
        groups = await cursor.to_list(length=100)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải danh sách nhóm.") from exc
    return [
        {
            "id": group["_id"],
            "name": group["name"],
            "members": group.get("members", []),
            "created_by": group.get("created_by", ""),
        }
        for group in groups
    ]


@app.get("/api/groups/{group_id}/messages")
async def get_group_messages(
    group_id: str,
    current_user: Annotated[str, Depends(get_current_username)],
    limit: int = Query(default=100, ge=1, le=200),
    before: str | None = Query(default=None),
):
    group_query: dict = {"$or": [{"room": group_id}, {"room_id": group_id}]}
    if before is not None:
        if not ObjectId.is_valid(before):
            raise HTTPException(status_code=400, detail="Mã tin nhắn phân trang không hợp lệ.")
        group_query["_id"] = {"$lt": ObjectId(before)}
    try:
        group = await database["groups"].find_one({"_id": group_id, "members": current_user})
        if not group:
            raise HTTPException(status_code=403, detail="Bạn không có quyền truy cập nhóm này.")
        cursor = (
            message_collection.find(group_query)
            .sort("_id", -1)
            .limit(limit)
        )
        messages = await cursor.to_list(length=limit)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải tin nhắn nhóm.") from exc
    for message in messages:
        message.setdefault("room", group_id)
        present_message(message)
    messages.reverse()
    return messages


@app.get("/api/groups/{group_id}/perspective-topics")
async def get_perspective_topics(
    group_id: str,
    current_user: Annotated[str, Depends(get_current_username)],
):
    await require_perspective_group(group_id, current_user)
    try:
        topics = (
            await perspective_topic_collection.find({"room": group_id})
            .sort("created_at", -1)
            .limit(30)
            .to_list(length=30)
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải các chủ đề đổi góc nhìn.") from exc
    return [present_perspective_topic(topic, current_user) for topic in topics]


@app.post("/api/groups/{group_id}/perspective-topics", status_code=201)
async def create_perspective_topic(
    group_id: str,
    data: PerspectiveTopicSchema,
    current_user: Annotated[str, Depends(get_current_username)],
):
    group = await require_perspective_group(group_id, current_user)
    members = group.get("members", [])
    if len(members) < 2:
        raise HTTPException(status_code=400, detail="Cần ít nhất hai thành viên để đổi góc nhìn.")
    now = datetime.datetime.now(datetime.timezone.utc)
    topic = {
        "_id": uuid.uuid4().hex,
        "room": group_id,
        "title": data.title,
        "situation": data.situation,
        "initial_thought": data.initial_thought,
        "creator": current_user,
        "members": members,
        "roles": assign_perspective_roles(members),
        "responses": {},
        "status": "active",
        "created_at": now,
    }
    try:
        await perspective_topic_collection.insert_one(topic)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tạo chủ đề đổi góc nhìn.") from exc
    return present_perspective_topic(topic, current_user)


@app.post("/api/groups/{group_id}/perspective-topics/{topic_id}/responses")
async def submit_perspective_response(
    group_id: str,
    topic_id: str,
    data: PerspectiveResponseSchema,
    current_user: Annotated[str, Depends(get_current_username)],
):
    await require_perspective_group(group_id, current_user)
    try:
        topic = await perspective_topic_collection.find_one({"_id": topic_id, "room": group_id})
        if not topic:
            raise HTTPException(status_code=404, detail="Không tìm thấy chủ đề đổi góc nhìn.")
        if current_user not in topic.get("members", []):
            raise HTTPException(status_code=403, detail="Bạn không tham gia chủ đề này.")
        if topic.get("status") != "active":
            raise HTTPException(status_code=409, detail="Chủ đề đã được mở gương, không thể sửa câu trả lời.")

        result = await perspective_topic_collection.update_one(
            {"_id": topic_id, "room": group_id, "status": "active"},
            {
                "$set": {
                    f"responses.{perspective_response_key(current_user)}": data.model_dump()
                }
            },
        )
        if not result.matched_count:
            raise HTTPException(status_code=409, detail="Chủ đề vừa được mở gương.")

        topic = await perspective_topic_collection.find_one({"_id": topic_id, "room": group_id})
        if len(topic.get("responses", {})) == len(topic.get("members", [])):
            await perspective_topic_collection.update_one(
                {"_id": topic_id, "room": group_id, "status": "active"},
                {
                    "$set": {
                        "status": "revealed",
                        "revealed_at": datetime.datetime.now(datetime.timezone.utc),
                    }
                },
            )
            topic = await perspective_topic_collection.find_one({"_id": topic_id, "room": group_id})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể lưu câu trả lời đổi góc nhìn.") from exc
    return present_perspective_topic(topic, current_user)


# ============================================================
# STORY ẢNH 24 GIỜ
# Ảnh lưu binary trong MongoDB (đĩa container Railway không bền),
# client nén trước (cạnh dài ~1280, JPEG) nên 1.5 MB là thoải mái.
# Hết hạn: lọc khi đọc + dọn khi tiện + chỉ mục TTL ở lifespan.
# ============================================================

STORY_IMAGE_SIGNATURES = {
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/webp": lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP",
}


def _story_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _as_utc(value) -> datetime.datetime | None:
    if not isinstance(value, datetime.datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(datetime.timezone.utc)


def effective_reactions(document: dict) -> list[dict]:
    """Danh sách reaction hiệu lực: like cũ (mảng likes) tính là ❤️ love,
    bản ghi reactions mới ghi đè cho cùng người dùng."""
    by_user: dict[str, str] = {}
    for name in document.get("likes", []) or []:
        if isinstance(name, str) and name:
            by_user[name] = "love"
    for item in document.get("reactions", []) or []:
        if isinstance(item, dict):
            name = item.get("username")
            reaction = item.get("reaction")
            if isinstance(name, str) and name and reaction in REACTION_TYPES:
                by_user[name] = reaction
    return [{"username": name, "reaction": reaction} for name, reaction in by_user.items()]


def reaction_summary(document: dict, username: str) -> dict:
    reactions = effective_reactions(document)
    counts: dict[str, int] = {}
    for item in reactions:
        counts[item["reaction"]] = counts.get(item["reaction"], 0) + 1
    top = sorted(counts, key=lambda kind: (-counts[kind], REACTION_TYPES.index(kind)))
    mine = next((item["reaction"] for item in reactions if item["username"] == username), None)
    return {
        "reaction_count": len(reactions),
        "reaction_counts": counts,
        "reactions_top": top[:3],
        "my_reaction": mine,
    }


def _next_reactions(document: dict, username: str, reaction: str) -> tuple[list[dict], str | None]:
    """Tính danh sách reactions mới khi đặt/đổi/bỏ (bấm lại cùng loại = bỏ)."""
    current = effective_reactions(document)
    mine = next((item["reaction"] for item in current if item["username"] == username), None)
    kept = [item for item in current if item["username"] != username]
    if mine == reaction:
        return kept, None
    kept.append({"username": username, "reaction": reaction})
    return kept, reaction


def present_story(story: dict, username: str, include_viewers: bool = False) -> dict:
    created_at = _as_utc(story.get("created_at"))
    expires_at = _as_utc(story.get("expires_at"))
    viewers = [name for name in story.get("viewers", []) if isinstance(name, str)]
    is_mine = story.get("username") == username
    presented = {
        "id": str(story.get("_id")),
        "username": story.get("username", ""),
        "caption": story.get("caption", ""),
        "image_url": f"/api/stories/{story.get('_id')}/image",
        "content_type": story.get("content_type", "image/jpeg"),
        "created_at": created_at.isoformat() if created_at else "",
        "expires_at": expires_at.isoformat() if expires_at else "",
        "is_mine": is_mine,
        "seen": is_mine or username in viewers,
        # Lượt xem chỉ chủ story mới thấy.
        "view_count": len(viewers) if is_mine else None,
        "my_reaction": reaction_summary(story, username)["my_reaction"],
        # Số cảm xúc chỉ chủ story thấy; người xem chỉ biết của mình.
        "reaction_count": reaction_summary(story, username)["reaction_count"] if is_mine else None,
        "reaction_counts": reaction_summary(story, username)["reaction_counts"] if is_mine else None,
        "reactions_top": reaction_summary(story, username)["reactions_top"] if is_mine else None,
    }
    if include_viewers and is_mine:
        presented["viewers"] = viewers
    return presented


async def _cleanup_expired_stories(now: datetime.datetime) -> None:
    try:
        await story_collection.delete_many({"expires_at": {"$lte": now}})
    except PyMongoError:
        logger.warning("Could not clean up expired stories.", exc_info=True)


async def _get_live_story(story_id: str) -> dict:
    if not ObjectId.is_valid(story_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy story.")
    try:
        story = await story_collection.find_one({"_id": ObjectId(story_id)})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải story.") from exc
    if not story:
        raise HTTPException(status_code=404, detail="Không tìm thấy story.")
    expires_at = _as_utc(story.get("expires_at"))
    if expires_at is None or expires_at <= _story_now():
        # Hết hạn thì coi như không còn, dọn luôn bản ghi.
        try:
            await story_collection.delete_one({"_id": story["_id"]})
        except PyMongoError:
            pass
        raise HTTPException(status_code=404, detail="Story đã hết hạn.")
    return story


@app.post("/api/stories", status_code=201)
async def create_story(
    file: Annotated[UploadFile, File()],
    username: Annotated[str, Depends(get_current_username)],
    caption: Annotated[str, Form(max_length=MAX_STORY_CAPTION_LENGTH)] = "",
):
    content_type = (getattr(file, "content_type", "") or "").split(";")[0].strip().lower()
    signature_matches = STORY_IMAGE_SIGNATURES.get(content_type)
    if not signature_matches:
        await file.close()
        raise HTTPException(status_code=400, detail="Story chỉ nhận ảnh JPEG, PNG hoặc WebP.")
    chunks = []
    total_size = 0
    try:
        while chunk := await file.read(64 * 1024):
            total_size += len(chunk)
            if total_size > MAX_STORY_IMAGE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Ảnh story vượt quá giới hạn 1,5 MB. Hãy chọn ảnh nhỏ hơn.",
                )
            chunks.append(chunk)
    finally:
        await file.close()
    image_data = b"".join(chunks)
    if not image_data or not signature_matches(image_data[:16]):
        raise HTTPException(status_code=400, detail="Nội dung tệp không phải ảnh hợp lệ.")

    now = _story_now()
    await _cleanup_expired_stories(now)
    try:
        active_count = await story_collection.count_documents(
            {"username": username, "expires_at": {"$gt": now}}
        )
        if active_count >= MAX_ACTIVE_STORIES_PER_USER:
            raise HTTPException(
                status_code=429,
                detail=f"Bạn đã có {MAX_ACTIVE_STORIES_PER_USER} story đang hiển thị. Hãy chờ story cũ hết hạn hoặc xóa bớt.",
            )
        document = {
            "username": username,
            "caption": caption.strip(),
            "image": image_data,
            "content_type": content_type,
            "created_at": now,
            "expires_at": now + timedelta(seconds=STORY_TTL_SECONDS),
            "viewers": [],
            "reactions": [],
        }
        result = await story_collection.insert_one(document)
        document["_id"] = result.inserted_id
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể đăng story.") from exc

    # Báo realtime qua inbox để thanh story của mọi người cập nhật ngay.
    await manager.broadcast_to_inboxes(
        {
            "type": "story_new",
            "username": username,
            "story_id": str(document["_id"]),
        },
        exclude_username=username,
    )
    return {"status": "ok", "story": present_story(document, username)}


@app.get("/api/stories")
async def list_stories(username: Annotated[str, Depends(get_current_username)]):
    now = _story_now()
    await _cleanup_expired_stories(now)
    try:
        stories = await story_collection.find(
            {"expires_at": {"$gt": now}},
            {"image": 0},
        ).sort("created_at", 1).to_list(length=500)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải story.") from exc

    groups_by_user: dict[str, list[dict]] = {}
    for story in stories:
        owner = story.get("username", "")
        if owner:
            groups_by_user.setdefault(owner, []).append(story)

    avatars: dict[str, str] = {}
    if groups_by_user:
        try:
            owners = await user_collection.find(
                {"username": {"$in": list(groups_by_user)}},
                {"username": 1, "avatar_url": 1, "_id": 0},
            ).to_list(length=500)
            avatars = {owner["username"]: owner.get("avatar_url", "") for owner in owners}
        except PyMongoError:
            avatars = {}

    groups = []
    for owner, owner_stories in groups_by_user.items():
        presented = [present_story(story, username) for story in owner_stories]
        latest = max(
            (_as_utc(story.get("created_at")) or now for story in owner_stories),
            default=now,
        )
        groups.append({
            "username": owner,
            "avatar_url": avatars.get(owner, ""),
            "is_me": owner == username,
            "has_unseen": any(not item["seen"] for item in presented),
            "latest_at": latest.isoformat(),
            "stories": presented,
        })
    # Của mình đầu tiên, rồi nhóm còn story chưa xem, mới nhất trước.
    groups.sort(key=lambda group: group["latest_at"], reverse=True)
    groups.sort(key=lambda group: (not group["is_me"], not group["has_unseen"]))
    return {"groups": groups}


@app.get("/api/stories/{story_id}")
async def get_story(
    story_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    story = await _get_live_story(story_id)
    return {"story": present_story(story, username, include_viewers=True)}


@app.get("/api/stories/{story_id}/image")
async def get_story_image(
    story_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    story = await _get_live_story(story_id)
    image_data = story.get("image")
    if not image_data:
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh story.")
    return Response(
        content=bytes(image_data),
        media_type=story.get("content_type", "image/jpeg"),
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/api/stories/{story_id}/view")
async def mark_story_viewed(
    story_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    story = await _get_live_story(story_id)
    if story.get("username") == username:
        return {
            "status": "ok",
            "seen": True,
            "view_count": len(story.get("viewers", [])),
        }
    try:
        await story_collection.update_one(
            {"_id": story["_id"]},
            {"$addToSet": {"viewers": username}},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể ghi nhận lượt xem story.") from exc
    return {"status": "ok", "seen": True}


@app.post("/api/stories/{story_id}/reaction")
async def react_to_story(
    story_id: str,
    data: ReactionSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    story = await _get_live_story(story_id)
    if story.get("username") == username:
        raise HTTPException(status_code=400, detail="Bạn không thể thả cảm xúc cho story của mình.")
    reactions, mine = _next_reactions(story, username, data.reaction)
    try:
        await story_collection.update_one(
            {"_id": story["_id"]}, {"$set": {"reactions": reactions}}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể thả cảm xúc.") from exc
    summary = reaction_summary({"reactions": reactions}, username)
    # Chỉ báo cho chủ story qua inbox (không phát cho mọi người).
    await manager.send_to_user_anywhere(
        story.get("username", ""),
        {
            "type": "story_reaction",
            "username": username,
            "story_id": story_id,
            "reaction": mine,
            "reaction_count": summary["reaction_count"],
            "reaction_counts": summary["reaction_counts"],
            "reactions_top": summary["reactions_top"],
        },
    )
    return {"status": "ok", **summary}


@app.delete("/api/stories/{story_id}")
async def delete_story(
    story_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    story = await _get_live_story(story_id)
    if story.get("username") != username:
        raise HTTPException(status_code=403, detail="Bạn chỉ có thể xóa story của mình.")
    try:
        await story_collection.delete_one({"_id": story["_id"]})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xóa story.") from exc
    await manager.broadcast_to_inboxes(
        {"type": "story_deleted", "username": username, "story_id": story_id},
        exclude_username=username,
    )
    return {"status": "ok"}


# ============================================================
# BẢNG TIN — bài đăng lâu dài kiểu Facebook/TikTok
# Khác story: không hết hạn, có thích/bình luận. Ảnh binary trong
# MongoDB, client nén trước (cạnh dài ~1280, JPEG) như story.
# Phân trang cursor theo _id (mới nhất trước); realtime qua inbox
# với sự kiện nhẹ — client chỉ áp dụng khi đang mở bảng tin.
# ============================================================


async def _feed_profiles(usernames) -> dict:
    """Hồ sơ hiển thị (tên + avatar) cho một loạt username, một truy vấn."""
    names = [name for name in dict.fromkeys(usernames) if name]
    if not names:
        return {}
    try:
        users = await user_collection.find(
            {"username": {"$in": names}},
            {"username": 1, "avatar_url": 1, "display_name": 1, "_id": 0},
        ).to_list(length=len(names))
    except PyMongoError:
        return {}
    return {user["username"]: user for user in users}


def present_feed_post(post: dict, username: str, profile: dict | None = None) -> dict:
    profile = profile or {}
    created_at = _as_utc(post.get("created_at"))
    summary = reaction_summary(post, username)
    has_video = bool(post.get("video_content_type"))
    has_image = bool(post.get("content_type")) and not has_video
    return {
        "id": str(post.get("_id")),
        "username": post.get("username", ""),
        "display_name": profile.get("display_name") or post.get("username", ""),
        "avatar_url": profile.get("avatar_url", ""),
        "caption": post.get("caption", ""),
        "has_image": has_image,
        "image_url": f"/api/feed/{post.get('_id')}/image" if has_image else None,
        "content_type": post.get("content_type", ""),
        "has_video": has_video,
        "video_url": f"/api/feed/{post.get('_id')}/video" if has_video else None,
        "video_content_type": post.get("video_content_type", ""),
        "video_duration": post.get("video_duration") or 0,
        "poster_url": (
            f"/api/feed/{post.get('_id')}/poster" if post.get("has_poster") else None
        ),
        "created_at": created_at.isoformat() if created_at else "",
        "is_mine": post.get("username") == username,
        # like_count/liked_by_me giữ cho client cũ; reactions là dữ liệu chính.
        "like_count": summary["reaction_count"],
        "liked_by_me": summary["my_reaction"] is not None,
        **summary,
        "comment_count": int(post.get("comment_count") or 0),
    }


def present_feed_comment(comment: dict, username: str, profile: dict | None = None) -> dict:
    profile = profile or {}
    created_at = _as_utc(comment.get("created_at"))
    return {
        "id": str(comment.get("_id")),
        "post_id": str(comment.get("post_id")),
        "username": comment.get("username", ""),
        "display_name": profile.get("display_name") or comment.get("username", ""),
        "avatar_url": profile.get("avatar_url", ""),
        "text": comment.get("text", ""),
        "created_at": created_at.isoformat() if created_at else "",
        "is_mine": comment.get("username") == username,
    }


async def _get_feed_post(post_id: str, *, include_image: bool = False) -> dict:
    if not ObjectId.is_valid(post_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy bài đăng.")
    projection = None if include_image else {"image": 0, "video": 0, "poster": 0}
    try:
        post = await feed_post_collection.find_one({"_id": ObjectId(post_id)}, projection)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải bài đăng.") from exc
    if not post:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài đăng.")
    return post


async def _read_upload_limited(file, max_bytes: int, too_big_detail: str) -> bytes:
    chunks = []
    total_size = 0
    try:
        while chunk := await file.read(256 * 1024):
            total_size += len(chunk)
            if total_size > max_bytes:
                raise HTTPException(status_code=413, detail=too_big_detail)
            chunks.append(chunk)
    finally:
        await file.close()
    return b"".join(chunks)


@app.post("/api/feed", status_code=201)
async def create_feed_post(
    username: Annotated[str, Depends(get_current_username)],
    caption: Annotated[str, Form(max_length=MAX_FEED_CAPTION_LENGTH)] = "",
    file: Annotated[UploadFile | None, File()] = None,
    poster: Annotated[UploadFile | None, File()] = None,
    duration: Annotated[float, Form(ge=0, le=3600)] = 0,
):
    caption = caption.strip()
    image_data = None
    content_type = ""
    video_data = None
    video_content_type = ""
    poster_data = None
    if file is not None and getattr(file, "filename", ""):
        file_type = (getattr(file, "content_type", "") or "").split(";")[0].strip().lower()
        if file_type in FEED_VIDEO_TYPES:
            # Video ngắn kiểu TikTok: giới hạn chặt vì Atlas M0 512 MB.
            if duration and duration > MAX_FEED_VIDEO_SECONDS + 1:
                await file.close()
                raise HTTPException(
                    status_code=400,
                    detail=f"Video dài quá {MAX_FEED_VIDEO_SECONDS} giây. Hãy quay/chọn video ngắn hơn.",
                )
            video_data = await _read_upload_limited(
                file, MAX_FEED_VIDEO_BYTES,
                "Video vượt quá giới hạn 8 MB. Hãy quay video ngắn hơn hoặc giảm chất lượng.",
            )
            if not video_data or not FEED_VIDEO_TYPES[file_type](video_data[:16]):
                raise HTTPException(status_code=400, detail="Nội dung tệp không phải video hợp lệ.")
            video_content_type = file_type
        elif file_type in STORY_IMAGE_SIGNATURES:
            image_data = await _read_upload_limited(
                file, MAX_FEED_IMAGE_BYTES,
                "Ảnh vượt quá giới hạn 1,5 MB. Hãy chọn ảnh nhỏ hơn.",
            )
            if not image_data or not STORY_IMAGE_SIGNATURES[file_type](image_data[:16]):
                raise HTTPException(status_code=400, detail="Nội dung tệp không phải ảnh hợp lệ.")
            content_type = file_type
        else:
            await file.close()
            raise HTTPException(
                status_code=400,
                detail="Bảng tin chỉ nhận ảnh JPEG/PNG/WebP hoặc video MP4/WebM/MOV.",
            )
    elif file is not None:
        await file.close()
    if poster is not None and getattr(poster, "filename", ""):
        # Ảnh bìa video = khung hình đầu, client trích và nén như ảnh thường.
        poster_type = (getattr(poster, "content_type", "") or "").split(";")[0].strip().lower()
        if video_data is not None and poster_type in STORY_IMAGE_SIGNATURES:
            poster_data = await _read_upload_limited(
                poster, MAX_FEED_IMAGE_BYTES, "Ảnh bìa video quá lớn."
            )
            if not poster_data or not STORY_IMAGE_SIGNATURES[poster_type](poster_data[:16]):
                poster_data = None  # Bìa hỏng thì bỏ bìa, không chặn đăng video.
        else:
            await poster.close()
    elif poster is not None:
        await poster.close()
    if not caption and image_data is None and video_data is None:
        raise HTTPException(
            status_code=400,
            detail="Hãy viết gì đó hoặc thêm một ảnh/video để đăng bài.",
        )

    now = _story_now()
    try:
        recent_count = await feed_post_collection.count_documents(
            {"username": username, "created_at": {"$gte": now - timedelta(hours=24)}}
        )
        if recent_count >= MAX_FEED_POSTS_PER_DAY:
            raise HTTPException(
                status_code=429,
                detail=f"Bạn đã đăng {MAX_FEED_POSTS_PER_DAY} bài trong 24 giờ. Hãy thử lại sau.",
            )
        document = {
            "username": username,
            "caption": caption,
            "image": image_data,
            "content_type": content_type,
            "video": video_data,
            "video_content_type": video_content_type,
            "video_duration": round(float(duration), 1) if video_data else 0,
            "poster": poster_data,
            "has_poster": bool(poster_data),
            "created_at": now,
            "likes": [],
            "reactions": [],
            "comment_count": 0,
        }
        result = await feed_post_collection.insert_one(document)
        document["_id"] = result.inserted_id
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể đăng bài.") from exc

    profiles = await _feed_profiles([username])
    await manager.broadcast_to_inboxes(
        {
            "type": "feed_post_new",
            "username": username,
            "post_id": str(document["_id"]),
        },
        exclude_username=username,
    )
    return {"status": "ok", "post": present_feed_post(document, username, profiles.get(username))}


@app.get("/api/feed")
async def list_feed(
    username: Annotated[str, Depends(get_current_username)],
    limit: Annotated[int, Query(ge=1, le=FEED_PAGE_SIZE_MAX)] = FEED_PAGE_SIZE_DEFAULT,
    cursor: str = "",
):
    query: dict = {}
    if cursor:
        if not ObjectId.is_valid(cursor):
            raise HTTPException(status_code=400, detail="Con trỏ phân trang không hợp lệ.")
        query["_id"] = {"$lt": ObjectId(cursor)}
    try:
        # Lấy dư một bài để biết còn trang sau hay không.
        posts = await feed_post_collection.find(query, {"image": 0, "video": 0, "poster": 0}).sort(
            "_id", -1
        ).to_list(length=limit + 1)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải bảng tin.") from exc
    has_more = len(posts) > limit
    posts = posts[:limit]
    # Ưu tiên bài của bạn bè/người đang theo dõi (và bài của mình) lên
    # trước trong mỗi trang tải; bài khác vẫn hiện ngay sau, phân trang
    # cursor giữ nguyên nên không bài nào bị mất.
    priority_authors = await friend_usernames(username) | await following_usernames(username)
    priority_authors.add(username)
    posts.sort(key=lambda post: post.get("username") not in priority_authors)
    profiles = await _feed_profiles([post.get("username", "") for post in posts])
    return {
        "posts": [
            present_feed_post(post, username, profiles.get(post.get("username", "")))
            for post in posts
        ],
        "next_cursor": str(min(post["_id"] for post in posts)) if has_more and posts else None,
    }


@app.get("/api/feed/{post_id}/image")
async def get_feed_post_image(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    post = await _get_feed_post(post_id, include_image=True)
    image_data = post.get("image")
    if not image_data:
        raise HTTPException(status_code=404, detail="Bài đăng này không có ảnh.")
    return Response(
        content=bytes(image_data),
        media_type=post.get("content_type", "image/jpeg"),
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/feed/{post_id}/video")
async def get_feed_post_video(
    post_id: str,
    request: Request,
    username: Annotated[str, Depends(get_current_username)],
):
    """Phát video ngắn; hỗ trợ Range để tua và phát mượt trên điện thoại."""
    post = await _get_feed_post(post_id, include_image=True)
    video_data = post.get("video")
    if not video_data:
        raise HTTPException(status_code=404, detail="Bài đăng này không có video.")
    data = bytes(video_data)
    total = len(data)
    media_type = post.get("video_content_type", "video/mp4")
    headers = {
        "Cache-Control": "private, max-age=86400",
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": "bytes",
    }
    range_header = request.headers.get("range", "")
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
    if match and (match.group(1) or match.group(2)):
        if match.group(1):
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else total - 1
        else:  # bytes=-N: N byte cuối
            start = max(0, total - int(match.group(2)))
            end = total - 1
        if start >= total or end < start:
            return Response(
                status_code=416,
                headers={**headers, "Content-Range": f"bytes */{total}"},
            )
        end = min(end, total - 1)
        return Response(
            content=data[start:end + 1],
            status_code=206,
            media_type=media_type,
            headers={
                **headers,
                "Content-Range": f"bytes {start}-{end}/{total}",
                "Content-Length": str(end - start + 1),
            },
        )
    return Response(
        content=data, media_type=media_type,
        headers={**headers, "Content-Length": str(total)},
    )


@app.get("/api/feed/{post_id}/poster")
async def get_feed_post_poster(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    post = await _get_feed_post(post_id, include_image=True)
    poster_data = post.get("poster")
    if not poster_data:
        raise HTTPException(status_code=404, detail="Video này không có ảnh bìa.")
    return Response(
        content=bytes(poster_data),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.delete("/api/feed/{post_id}")
async def delete_feed_post(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    post = await _get_feed_post(post_id)
    if post.get("username") != username:
        raise HTTPException(status_code=403, detail="Bạn chỉ có thể xóa bài của mình.")
    try:
        await feed_post_collection.delete_one({"_id": post["_id"]})
        await feed_comment_collection.delete_many({"post_id": post["_id"]})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xóa bài đăng.") from exc
    await manager.broadcast_to_inboxes(
        {"type": "feed_post_deleted", "username": username, "post_id": post_id},
        exclude_username=username,
    )
    return {"status": "ok"}


async def _apply_feed_reaction(post: dict, username: str, reaction: str) -> dict:
    reactions, mine = _next_reactions(post, username, reaction)
    try:
        await feed_post_collection.update_one(
            {"_id": post["_id"]},
            {"$set": {"reactions": reactions}, "$pull": {"likes": username}},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể cập nhật cảm xúc.") from exc
    summary = reaction_summary({"reactions": reactions}, username)
    owner = post.get("username", "")
    if mine and owner and owner != username:
        async def _push_reaction():
            name = await display_name_of(username)
            await send_push_to_user(
                owner, "KaratChat",
                f"{name} đã thả {REACTION_EMOJI.get(mine, '❤️')} vào bài đăng của bạn",
                url="/?open=feed", tag=f"feed-{post['_id']}", kind="feed",
            )
        schedule_push(_push_reaction())
    await manager.broadcast_to_inboxes(
        {
            "type": "feed_post_reaction",
            "username": username,
            "post_id": str(post["_id"]),
            "reaction": mine,
            **summary,
            # Tương thích client cũ nghe sự kiện thích.
            "like_count": summary["reaction_count"],
        },
        exclude_username=username,
    )
    return summary


@app.post("/api/feed/{post_id}/reaction")
async def react_to_feed_post(
    post_id: str,
    data: ReactionSchema,
    username: Annotated[str, Depends(get_current_username)],
):
    post = await _get_feed_post(post_id)
    summary = await _apply_feed_reaction(post, username, data.reaction)
    return {
        "status": "ok",
        **summary,
        "liked": summary["my_reaction"] is not None,
        "like_count": summary["reaction_count"],
    }


@app.get("/api/feed/{post_id}/reactions")
async def list_feed_reactions(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    post = await _get_feed_post(post_id)
    reactions = effective_reactions(post)
    profiles = await _feed_profiles([item["username"] for item in reactions])
    items = []
    for item in reactions:
        profile = profiles.get(item["username"], {})
        items.append({
            "username": item["username"],
            "display_name": profile.get("display_name") or item["username"],
            "avatar_url": profile.get("avatar_url", ""),
            "reaction": item["reaction"],
            "is_me": item["username"] == username,
        })
    items.sort(key=lambda item: REACTION_TYPES.index(item["reaction"]))
    return {"reactions": items, **reaction_summary(post, username)}


@app.post("/api/feed/{post_id}/like")
async def toggle_feed_like(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    """Tương thích cũ: bấm thích nhanh = thả/bỏ ❤️ love."""
    post = await _get_feed_post(post_id)
    summary = await _apply_feed_reaction(post, username, "love")
    return {
        "status": "ok",
        "liked": summary["my_reaction"] is not None,
        "like_count": summary["reaction_count"],
        **summary,
    }


@app.get("/api/feed/{post_id}/comments")
async def list_feed_comments(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
    limit: Annotated[int, Query(ge=1, le=FEED_COMMENTS_PAGE_SIZE_MAX)] = FEED_COMMENTS_PAGE_SIZE_DEFAULT,
    cursor: str = "",
):
    post = await _get_feed_post(post_id)
    query: dict = {"post_id": post["_id"]}
    if cursor:
        if not ObjectId.is_valid(cursor):
            raise HTTPException(status_code=400, detail="Con trỏ phân trang không hợp lệ.")
        query["_id"] = {"$gt": ObjectId(cursor)}
    try:
        comments = await feed_comment_collection.find(query).sort(
            "_id", 1
        ).to_list(length=limit + 1)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải bình luận.") from exc
    has_more = len(comments) > limit
    comments = comments[:limit]
    profiles = await _feed_profiles([comment.get("username", "") for comment in comments])
    return {
        "comments": [
            present_feed_comment(comment, username, profiles.get(comment.get("username", "")))
            for comment in comments
        ],
        "next_cursor": str(comments[-1]["_id"]) if has_more and comments else None,
        "comment_count": int(post.get("comment_count") or 0),
    }


@app.post("/api/feed/{post_id}/comments", status_code=201)
async def create_feed_comment(
    post_id: str,
    username: Annotated[str, Depends(get_current_username)],
    data: FeedCommentSchema,
):
    post = await _get_feed_post(post_id)
    now = _story_now()
    try:
        recent_count = await feed_comment_collection.count_documents(
            {"username": username, "created_at": {"$gte": now - timedelta(hours=1)}}
        )
        if recent_count >= MAX_FEED_COMMENTS_PER_HOUR:
            raise HTTPException(
                status_code=429,
                detail="Bạn bình luận hơi nhanh. Hãy chờ một lúc rồi thử lại.",
            )
        document = {
            "post_id": post["_id"],
            "username": username,
            "text": data.text,
            "created_at": now,
        }
        result = await feed_comment_collection.insert_one(document)
        document["_id"] = result.inserted_id
        await feed_post_collection.update_one(
            {"_id": post["_id"]}, {"$inc": {"comment_count": 1}}
        )
        refreshed = await feed_post_collection.find_one(
            {"_id": post["_id"]}, {"comment_count": 1}
        )
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể gửi bình luận.") from exc
    comment_count = int((refreshed or {}).get("comment_count") or 0)
    profiles = await _feed_profiles([username])
    presented = present_feed_comment(document, username, profiles.get(username))
    owner = post.get("username", "")
    if owner and owner != username:
        async def _push_comment():
            name = await display_name_of(username)
            await send_push_to_user(
                owner, "KaratChat",
                f"{name} đã bình luận: {push_snippet(data.text, 90)}",
                url="/?open=feed", tag=f"feed-{post_id}", kind="feed",
            )
        schedule_push(_push_comment())
    await manager.broadcast_to_inboxes(
        {
            "type": "feed_comment_new",
            "username": username,
            "post_id": post_id,
            "comment": presented,
            "comment_count": comment_count,
        },
        exclude_username=username,
    )
    return {"status": "ok", "comment": presented, "comment_count": comment_count}


@app.delete("/api/feed/{post_id}/comments/{comment_id}")
async def delete_feed_comment(
    post_id: str,
    comment_id: str,
    username: Annotated[str, Depends(get_current_username)],
):
    post = await _get_feed_post(post_id)
    if not ObjectId.is_valid(comment_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy bình luận.")
    try:
        comment = await feed_comment_collection.find_one(
            {"_id": ObjectId(comment_id), "post_id": post["_id"]}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể tải bình luận.") from exc
    if not comment:
        raise HTTPException(status_code=404, detail="Không tìm thấy bình luận.")
    # Người viết bình luận hoặc chủ bài đều xóa được.
    if username not in {comment.get("username"), post.get("username")}:
        raise HTTPException(status_code=403, detail="Bạn không có quyền xóa bình luận này.")
    try:
        await feed_comment_collection.delete_one({"_id": comment["_id"]})
        await feed_post_collection.update_one(
            {"_id": post["_id"], "comment_count": {"$gt": 0}},
            {"$inc": {"comment_count": -1}},
        )
        refreshed = await feed_post_collection.find_one(
            {"_id": post["_id"]}, {"comment_count": 1}
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xóa bình luận.") from exc
    comment_count = int((refreshed or {}).get("comment_count") or 0)
    await manager.broadcast_to_inboxes(
        {
            "type": "feed_comment_deleted",
            "username": username,
            "post_id": post_id,
            "comment_id": comment_id,
            "comment_count": comment_count,
        },
        exclude_username=username,
    )
    return {"status": "ok", "comment_count": comment_count}


UPLOAD_TYPES = {
    "image/jpeg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
    "image/png": (".png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    "image/gif": (".gif", lambda data: data.startswith((b"GIF87a", b"GIF89a"))),
    "image/webp": (
        ".webp",
        lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    ),
    "video/mp4": (".mp4", lambda data: len(data) >= 8 and data[4:8] == b"ftyp"),
    "video/webm": (".webm", lambda data: data.startswith(b"\x1a\x45\xdf\xa3")),
    "audio/mpeg": (".mp3", lambda data: data.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))),
    "audio/mp3": (".mp3", lambda data: data.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))),
    "audio/ogg": (".ogg", lambda data: data.startswith(b"OggS")),
    "audio/wav": (".wav", lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WAVE"),
    "audio/webm": (".webm", lambda data: data.startswith(b"\x1a\x45\xdf\xa3")),
    "audio/mp4": (".m4a", lambda data: len(data) >= 8 and data[4:8] == b"ftyp"),
}


@app.post("/api/upload", status_code=201)
async def upload_file(
    request: Request,
    file: Annotated[UploadFile, File()],
    _: Annotated[str, Depends(get_current_username)],
):
    temporary_path: Path | None = None
    normalized_content_type = (getattr(file, "content_type", "") or "").split(";")[0].strip().lower()
    inferred_extension = ""
    filename_value = getattr(file, "filename", None)
    if filename_value:
        suffix = Path(str(filename_value)).suffix.lower()
        if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".webm", ".mp3", ".ogg", ".wav", ".m4a"}:
            inferred_extension = suffix

    try:
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > MAX_UPLOAD_BYTES + 1024 * 1024:
            raise HTTPException(status_code=413, detail="Tệp vượt quá giới hạn 20 MB.")

        upload_type = UPLOAD_TYPES.get(normalized_content_type)
        if not upload_type and inferred_extension:
            upload_type = {
                ".jpg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
                ".jpeg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
                ".png": (".png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
                ".gif": (".gif", lambda data: data.startswith((b"GIF87a", b"GIF89a"))),
                ".webp": (".webp", lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"),
                ".mp4": (".mp4", lambda data: len(data) >= 8 and data[4:8] == b"ftyp"),
                ".webm": (".webm", lambda data: data.startswith(b"\x1a\x45\xdf\xa3")),
                ".mp3": (".mp3", lambda data: data.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))),
                ".ogg": (".ogg", lambda data: data.startswith(b"OggS")),
                ".wav": (".wav", lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WAVE"),
                ".m4a": (".m4a", lambda data: len(data) >= 8 and data[4:8] == b"ftyp"),
            }.get(inferred_extension)

        if not upload_type:
            raise HTTPException(status_code=400, detail="Định dạng tệp không được hỗ trợ.")

        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        extension, signature_matches = upload_type
        total_size = 0
        signature = bytearray()
        with tempfile.NamedTemporaryFile(dir=UPLOAD_DIR, suffix=".tmp", delete=False) as temporary_file:
            temporary_path = Path(temporary_file.name)
            while chunk := await file.read(64 * 1024):
                total_size += len(chunk)
                if total_size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Tệp vượt quá giới hạn 20 MB.")
                signature.extend(chunk[: max(0, 12 - len(signature))])
                temporary_file.write(chunk)
        if not signature or not signature_matches(signature):
            raise HTTPException(status_code=400, detail="Nội dung tệp không khớp với định dạng đã chọn.")
        filename = f"{uuid.uuid4().hex}{extension}"
        os.replace(temporary_path, UPLOAD_DIR / filename)
        temporary_path = None
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()
        await file.close()

    media_category = (
        "image" if normalized_content_type.startswith("image/")
        else "audio" if normalized_content_type.startswith("audio/")
        else "video"
    )
    if media_category == "video" and inferred_extension in {".mp3", ".wav", ".ogg", ".m4a"}:
        media_category = "audio"

    return {
        "url": f"/uploads/{filename}",
        "type": media_category,
    }


@app.get("/uploads/{filename}")
async def get_uploaded_file(
    filename: str,
    username: Annotated[str, Depends(get_current_username)],
):
    if not re.fullmatch(
        r"(?:[a-f0-9]{32}|[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\.(?:jpeg|jpg|png|gif|webp|mp4|webm|mp3|ogg|wav|m4a)",
        filename,
    ):
        raise HTTPException(status_code=404, detail="Không tìm thấy tệp.")
    file_path = UPLOAD_DIR / filename
    upload_url = f"/uploads/{filename}"
    try:
        avatar_owner = await user_collection.find_one({"avatar_url": upload_url}, {"_id": 1})
        message = None
        if not avatar_owner:
            message = await message_collection.find_one(
                {
                    "content": upload_url,
                    "$or": [{"room": {"$exists": True}}, {"room_id": {"$exists": True}}],
                },
                {"room": 1, "room_id": 1},
            )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Không thể xác thực quyền xem tệp.") from exc
    room = message.get("room", message.get("room_id", "")) if message else ""
    is_authorized = bool(avatar_owner) or (
        bool(message) and await is_room_member(room, username)
    )
    if not is_authorized or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy tệp.")
    media_type = {
        ".jpeg": "image/jpeg",
        ".jpg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
    }.get(file_path.suffix.lower(), "application/octet-stream")
    return FileResponse(
        file_path,
        media_type=media_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


# Icon PWA nhúng base64 trong app_icons.py (file text) thay cho file PNG
# vật lý trong chat-app/ vì công cụ đẩy GitHub chỉ nhận UTF-8. Giải mã
# một lần lúc khởi động; route đặt trước mount tĩnh để giữ nguyên URL
# /icon-192.png, /icon-512.png mà manifest/service worker tham chiếu.
APP_ICON_PNG_BYTES = {
    192: base64.b64decode(ICON_192_PNG_BASE64),
    512: base64.b64decode(ICON_512_PNG_BASE64),
}


@app.get("/icon-192.png", include_in_schema=False)
async def get_app_icon_192():
    return Response(
        content=APP_ICON_PNG_BYTES[192],
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=604800"},
    )


@app.get("/icon-512.png", include_in_schema=False)
async def get_app_icon_512():
    return Response(
        content=APP_ICON_PNG_BYTES[512],
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=604800"},
    )


app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")