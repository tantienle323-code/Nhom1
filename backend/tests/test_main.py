import asyncio
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main


class AuthTests(unittest.TestCase):
    def test_registration_normalizes_vietnamese_phone_number(self):
        registration = main.RegisterSchema(
            username="alice",
            password="password123",
            phone="0912 345 678",
        )
        self.assertEqual(registration.phone, "+84912345678")

    def test_registration_rejects_invalid_phone_number(self):
        with self.assertRaises(ValidationError):
            main.RegisterSchema(username="alice", password="password123", phone="not-a-phone")

    def test_profile_normalizes_phone_number(self):
        profile = main.UpdateProfileSchema(phone="+84 (912) 345-678")
        self.assertEqual(profile.phone, "+84912345678")

    def test_profile_accepts_uploaded_image_avatar_path(self):
        profile = main.UpdateProfileSchema(avatar_url=f"/uploads/{'a' * 32}.png")
        self.assertEqual(profile.avatar_url, f"/uploads/{'a' * 32}.png")

    def test_profile_rejects_untrusted_local_avatar_path(self):
        with self.assertRaises(ValidationError):
            main.UpdateProfileSchema(avatar_url="/uploads/avatar.png")

    def test_password_hash_preserves_whitespace(self):
        hashed = main.hash_password("password with spaces ")
        self.assertTrue(main.verify_password("password with spaces ", hashed))
        self.assertFalse(main.verify_password("password with spaces", hashed))

    def test_access_token_round_trip_and_tamper_detection(self):
        token = main.create_access_token("alice")
        self.assertEqual(main.decode_access_token(token), "alice")
        with self.assertRaises(HTTPException) as error:
            main.decode_access_token(token[:-1] + ("A" if token[-1] != "A" else "B"))
        self.assertEqual(error.exception.status_code, 401)

    def test_expired_access_token_is_rejected(self):
        with patch.object(main, "TOKEN_TTL_SECONDS", -1):
            token = main.create_access_token("alice")
        with self.assertRaises(HTTPException):
            main.decode_access_token(token)

    def test_invalid_auth_input_is_rejected(self):
        with self.assertRaises(ValidationError):
            main.AuthSchema(username="a!", password="short")
        with self.assertRaises(ValidationError):
            main.AuthSchema(username="alice", password="mật_khẩu" * 10)

    def test_private_room_id_is_order_independent(self):
        self.assertEqual(main.private_room_id("alice", "bob"), main.private_room_id("bob", "alice"))

    def test_room_membership_is_checked_against_registered_users(self):
        class Cursor:
            async def to_list(self, length):
                return [{"username": "bob"}]

        class Users:
            def find(self, query, projection):
                return Cursor()

        with patch.object(main, "user_collection", Users()):
            self.assertTrue(asyncio.run(main.is_room_member("chat_alice_bob", "alice")))
            self.assertFalse(asyncio.run(main.is_room_member("chat_alice_eve", "alice")))

    def test_auth_dependency_rejects_missing_credentials(self):
        with self.assertRaises(HTTPException) as error:
            asyncio.run(main.get_current_username(None))
        self.assertEqual(error.exception.status_code, 401)


class ChatUpgradeTests(unittest.IsolatedAsyncioTestCase):
    async def test_friend_search_returns_no_phone_number(self):
        class Users:
            async def find_one(self, query, projection):
                self.query = query
                self.projection = projection
                return {"username": "bob", "phone": "+84912345678", "bio": "Hello"}

        class ChatStates:
            async def update_one(self, query, update, upsert):
                self.query = query
                self.update = update
                self.upsert = upsert

        users = Users()
        chat_states = ChatStates()
        with (
            patch.object(main, "user_collection", users),
            patch.object(main, "chat_state_collection", chat_states),
        ):
            result = await main.search_friend_by_phone("+84 912 345 678", "alice")
        self.assertEqual(result["username"], "bob")
        self.assertNotIn("phone", result)
        self.assertEqual(users.query, {"phone": "+84912345678"})
        self.assertEqual(chat_states.query, {"_id": "alice"})
        self.assertEqual(chat_states.update, {"$addToSet": {"contacts": "bob"}})
        self.assertTrue(chat_states.upsert)

    async def test_contacts_returns_saved_users_in_saved_order(self):
        class ChatStates:
            async def find_one(self, query):
                self.query = query
                return {"contacts": ["carol", "bob", "carol"]}

        class Cursor:
            async def to_list(self, length):
                return [
                    {"username": "bob", "bio": "B"},
                    {"username": "carol", "bio": "C"},
                ]

        class Users:
            def find(self, query, projection):
                self.query = query
                return Cursor()

        chat_states = ChatStates()
        users = Users()
        with (
            patch.object(main, "chat_state_collection", chat_states),
            patch.object(main, "user_collection", users),
        ):
            result = await main.get_contacts("alice")

        self.assertEqual(chat_states.query, {"_id": "alice"})
        self.assertEqual(users.query, {"username": {"$in": ["carol", "bob"]}})
        self.assertEqual([contact["username"] for contact in result], ["carol", "bob"])

    async def test_friend_search_does_not_find_self(self):
        class Users:
            async def find_one(self, *_):
                return {"username": "alice", "bio": ""}

        with patch.object(main, "user_collection", Users()):
            with self.assertRaises(HTTPException) as error:
                await main.search_friend_by_phone("0912345678", "alice")
        self.assertEqual(error.exception.status_code, 404)

    async def test_profile_only_returns_phone_to_the_owner(self):
        class Users:
            async def find_one(self, *_):
                return {
                    "_id": "user-id",
                    "username": "alice",
                    "phone": "+84912345678",
                    "password": "hashed",
                }

        with patch.object(main, "user_collection", Users()):
            own_profile = await main.get_profile("alice", "alice")
            other_profile = await main.get_profile("alice", "bob")
        self.assertEqual(own_profile["phone"], "+84912345678")
        self.assertNotIn("phone", other_profile)
        self.assertNotIn("password", other_profile)

    async def test_friend_request_is_created_for_exact_phone_match(self):
        class Users:
            async def find_one(self, query, projection):
                self.query = query
                return {"username": "bob"}

        class Requests:
            async def find_one(self, query):
                self.existing_query = query
                return None

            async def insert_one(self, data):
                self.inserted = data

        users = Users()
        requests = Requests()
        with (
            patch.object(main, "user_collection", users),
            patch.object(main, "friend_request_collection", requests),
        ):
            result = await main.send_friend_request(
                main.FriendRequestSchema(phone="0912345678"),
                "alice",
            )
        self.assertEqual(result, {"status": "ok", "username": "bob"})
        self.assertEqual(users.query, {"phone": "+84912345678"})
        self.assertEqual(requests.inserted["sender"], "alice")
        self.assertEqual(requests.inserted["recipient"], "bob")
        self.assertEqual(requests.inserted["status"], "pending")

    async def test_youtube_search_requires_server_api_key(self):
        with patch.object(main, "YOUTUBE_API_KEY", ""):
            with self.assertRaises(HTTPException) as error:
                await main.search_youtube_videos("lofi", "alice")
        self.assertEqual(error.exception.status_code, 503)

    async def test_youtube_search_returns_safe_video_results(self):
        response_data = {
            "items": [
                {
                    "id": {"videoId": "abcdefghijk"},
                    "snippet": {
                        "title": "Lo-fi mix",
                        "channelTitle": "Music channel",
                        "thumbnails": {"medium": {"url": "https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg"}},
                    },
                },
                {"id": {"videoId": "invalid"}, "snippet": {"title": "Ignore"}},
            ],
        }
        with (
            patch.object(main, "YOUTUBE_API_KEY", "server-only-key"),
            patch.object(main.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(response_data).encode())) as open_url,
        ):
            result = await main.search_youtube_videos("  lofi  ", "alice")

        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["video_id"], "abcdefghijk")
        self.assertEqual(result["items"][0]["title"], "Lo-fi mix")
        self.assertIn("key=server-only-key", open_url.call_args.args[0].full_url)
        self.assertIn("q=lofi", open_url.call_args.args[0].full_url)

    async def test_shared_content_is_member_scoped_and_extracts_images_and_links(self):
        class Cursor:
            def sort(self, *_):
                return self

            def limit(self, *_):
                return self

            async def to_list(self, length):
                return [
                    {
                        "_id": "image-1",
                        "sender": "bob",
                        "timestamp": "12:30",
                        "content": "/uploads/photo.JPG",
                    },
                    {
                        "_id": "link-1",
                        "sender": "alice",
                        "timestamp": "12:31",
                        "content": "Xem nhé https://example.com/page.",
                    },
                    {
                        "_id": "deleted-1",
                        "content": "https://example.com/deleted",
                        "is_deleted": True,
                    },
                ]

        class Messages:
            def find(self, query):
                self.query = query
                return Cursor()

        messages = Messages()
        with (
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "message_collection", messages),
        ):
            result = await main.get_shared_room_content("chat_alice_bob", "alice")

        self.assertEqual(result["images"][0]["url"], "/uploads/photo.JPG")
        self.assertEqual(result["links"][0]["url"], "https://example.com/page")
        self.assertIn({"room": "chat_alice_bob"}, messages.query["$and"][0]["$or"])

    async def test_shared_content_rejects_non_members(self):
        with patch.object(main, "is_room_member", new=AsyncMock(return_value=False)):
            with self.assertRaises(HTTPException) as error:
                await main.get_shared_room_content("group_private", "alice")
        self.assertEqual(error.exception.status_code, 403)

    async def test_message_rate_limit_caps_room_user_pair(self):
        key = ("group_rate_test", "alice")
        main.message_rate_events.pop(key, None)
        with patch.object(main.time, "monotonic", side_effect=[100.0] * 9):
            for _ in range(main.MESSAGE_RATE_LIMIT):
                self.assertTrue(await main.allow_chat_message(*key))
            self.assertFalse(await main.allow_chat_message(*key))
        main.message_rate_events.pop(key, None)

    async def test_message_search_is_member_scoped_and_escapes_regex(self):
        class Cursor:
            def sort(self, *_):
                return self

            def limit(self, *_):
                return self

            async def to_list(self, length):
                return [{
                    "_id": main.ObjectId(),
                    "room": "group_search",
                    "sender": "bob",
                    "content": "literal a.b",
                    "reactions": {},
                }]

        class Messages:
            def find(self, query):
                self.query = query
                return Cursor()

        messages = Messages()
        with (
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "message_collection", messages),
        ):
            result = await main.search_room_messages(
                "group_search",
                "alice",
                q="a.b",
                sender="bob",
                date_from=None,
                date_to=None,
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(messages.query["sender"], "bob")
        self.assertEqual(messages.query["content"]["$regex"], "a\\.b")

    async def test_pin_preferences_are_validated_against_room_membership(self):
        updates = []

        class State:
            async def update_one(self, query, update, upsert):
                updates.append((query, update, upsert))

        with (
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "chat_state_collection", State()),
        ):
            result = await main.set_pinned_room(
                main.PinnedRoomSchema(room="group_demo", pinned=True),
                "alice",
            )
        self.assertEqual(result, {"room": "group_demo", "pinned": True})
        self.assertEqual(updates[0][1], {"$addToSet": {"pinned_rooms": "group_demo"}})

    async def test_unread_state_uses_per_room_read_cursors(self):
        private_room = main.private_room_id("alice", "bob")
        group_room = "group_demo"
        cursor_id = main.ObjectId()

        class Cursor:
            async def to_list(self, length):
                return [{"_id": group_room}]

        class Groups:
            def find(self, query, projection):
                return Cursor()

        class Database:
            def __getitem__(self, name):
                if name != "groups":
                    raise AssertionError(name)
                return Groups()

        class Users:
            def find(self, query, projection):
                class UserCursor:
                    async def to_list(self, length):
                        return [{"username": "bob"}]
                return UserCursor()

        class Messages:
            async def distinct(self, field, query):
                return [private_room, group_room]

            async def count_documents(self, query):
                if query["room"] == private_room:
                    self.private_query = query
                    return 2
                self.group_query = query
                return 1

        class State:
            async def find_one(self, query):
                if query["_id"] == "alice":
                    return {"pinned_rooms": [group_room]}
                if query["_id"] == main.chat_room_state_id("alice", group_room):
                    return {"read_cursor": str(cursor_id)}
                return None

        messages = Messages()
        with (
            patch.object(main, "database", Database()),
            patch.object(main, "user_collection", Users()),
            patch.object(main, "message_collection", messages),
            patch.object(main, "chat_state_collection", State()),
        ):
            result = await main.get_chat_state("alice")

        self.assertEqual(result["unread_counts"], {private_room: 2, group_room: 1})
        self.assertEqual(result["total_unread"], 3)
        self.assertEqual(result["pinned_rooms"], [group_room])
        self.assertNotIn("_id", messages.private_query)
        self.assertEqual(messages.group_query["_id"]["$gt"], cursor_id)

    async def test_mark_chat_read_advances_cursor_and_broadcasts_receipt(self):
        message_id = main.ObjectId()
        updates = []
        room = "group_receipts"

        class Messages:
            async def find_one(self, query, projection, sort):
                return {"_id": message_id}

            async def update_many(self, query, update):
                updates.append((query, update))

        class State:
            async def update_one(self, query, update, upsert):
                updates.append((query, update, upsert))

        manager = type("Manager", (), {"broadcast_to_room": AsyncMock()})()
        with (
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "message_collection", Messages()),
            patch.object(main, "chat_state_collection", State()),
            patch.object(main, "manager", manager),
        ):
            result = await main.mark_chat_read(room, "alice")

        self.assertEqual(result["read_cursor"], str(message_id))
        self.assertEqual(updates[1][0]["_id"]["$lte"], message_id)
        self.assertIn("read_by.", next(iter(updates[1][1]["$set"])))
        manager.broadcast_to_room.assert_awaited_once_with(
            room, {"type": "read_receipt", "reader": "alice"}
        )

    async def test_empty_room_read_cursor_tracks_future_messages(self):
        state_updates = []

        class Messages:
            async def find_one(self, query, projection, sort):
                return None

            async def update_many(self, query, update):
                self.update = (query, update)

        class State:
            async def update_one(self, query, update, upsert):
                state_updates.append(update["$set"]["read_cursor"])

        with (
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "message_collection", Messages()),
            patch.object(main, "chat_state_collection", State()),
            patch.object(main, "manager", type(
                "Manager", (), {"broadcast_to_room": AsyncMock()}
            )()),
        ):
            result = await main.mark_chat_read("group_empty", "alice")

        self.assertEqual(result["read_cursor"], state_updates[0])
        self.assertTrue(main.ObjectId.is_valid(state_updates[0]))


class PrivateWorldTests(unittest.IsolatedAsyncioTestCase):
    async def test_world_progress_counts_messages_memories_and_games(self):
        progress = main.build_world_progress(message_count=5, memory_count=1, game_count=1)

        self.assertEqual(progress["score"], 30)
        self.assertEqual(progress["name"], "Quán quen")
        self.assertEqual(progress["level"], 3)
        self.assertEqual(progress["progress"], 0)

    async def test_world_requires_another_member_of_the_private_chat(self):
        with self.assertRaises(HTTPException) as self_chat:
            await main.require_world_room("alice", "alice")
        self.assertEqual(self_chat.exception.status_code, 400)

        with patch.object(main, "is_room_member", new=AsyncMock(return_value=False)):
            with self.assertRaises(HTTPException) as unknown_chat:
                await main.require_world_room("eve", "alice")
        self.assertEqual(unknown_chat.exception.status_code, 404)

    async def test_memory_schema_rejects_blank_title_and_trims_text(self):
        with self.assertRaises(ValidationError):
            main.WorldMemorySchema(title="   ")

        memory = main.WorldMemorySchema(title="  First memory  ", note="  A note  ")
        self.assertEqual(memory.title, "First memory")
        self.assertEqual(memory.note, "A note")

    async def test_shared_pet_schema_normalizes_name_and_rejects_unknown_species(self):
        pet = main.SharedPetCreateSchema(name="  Bánh Bao  ", species="rabbit")
        self.assertEqual(pet.name, "Bánh Bao")
        self.assertEqual(pet.species, "rabbit")
        self.assertEqual(pet.timezone_offset_minutes, 0)
        with self.assertRaises(ValidationError):
            main.SharedPetCreateSchema(name="   ", species="cat")
        with self.assertRaises(ValidationError):
            main.SharedPetCreateSchema(name="Miu", species="unicorn")
        with self.assertRaises(ValidationError):
            main.SharedPetCreateSchema(
                name="Miu",
                species="cat",
                timezone_offset_minutes=1000,
            )
        self.assertEqual(main.SharedPetActionSchema(action="groom").action, "groom")

    async def test_shared_pet_progress_is_persistent_and_does_not_decay(self):
        created_at = main.datetime.datetime.now(main.datetime.timezone.utc)
        pet = {
            "name": "Bánh Bao",
            "species": "cat",
            "created_by": "alice",
            "created_at": created_at,
            "experience": 55,
            "affection": 4,
            "interactions": 4,
        }

        presented = main.present_shared_pet(pet)

        self.assertEqual(presented["level"], 2)
        self.assertEqual(presented["experience_in_level"], 5)
        self.assertEqual(presented["affection"], 4)
        self.assertEqual(presented["emoji"], "🐱")
        self.assertIn("hunger", presented["needs"])

    async def test_shared_pet_needs_evolve_gently_and_nighttime_rest_restores_energy(self):
        start = main.datetime.datetime(2026, 11, 7, 8, tzinfo=main.datetime.timezone.utc)
        pet = {
            "name": "Bánh Bao",
            "species": "cat",
            "created_by": "alice",
            "created_at": start,
            "last_updated": start,
        }

        awake = main.advance_shared_pet(pet, start + main.datetime.timedelta(hours=8))
        night_start = start.replace(hour=22)
        pet["last_updated"] = night_start
        asleep = main.advance_shared_pet(
            pet,
            night_start + main.datetime.timedelta(hours=8),
        )

        self.assertAlmostEqual(awake["hunger"], 77.8)
        self.assertAlmostEqual(awake["energy"], 67.2)
        self.assertAlmostEqual(awake["happiness"], 71.4)
        self.assertAlmostEqual(asleep["energy"], 100)
        self.assertTrue(asleep["sleeping"])
        self.assertGreater(asleep["hunger"], 70)

    async def test_shared_pet_sleep_schedule_uses_adopting_browser_timezone(self):
        utc_now = main.datetime.datetime(2026, 11, 7, 15, tzinfo=main.datetime.timezone.utc)
        pet = {
            "name": "Mochi",
            "species": "rabbit",
            "created_by": "alice",
            "created_at": utc_now,
        }

        presented = main.present_shared_pet(pet, utc_now, timezone_offset_minutes=-420)

        self.assertTrue(presented["sleeping"])
        self.assertEqual(presented["activity"], "sleeping")

    async def test_shared_pet_care_actions_restore_the_matching_need(self):
        now = main.datetime.datetime(2026, 11, 7, 12, tzinfo=main.datetime.timezone.utc)
        pet = {
            "hunger": 40,
            "energy": 60,
            "happiness": 50,
            "cleanliness": 30,
            "created_at": now,
            "last_updated": now,
        }

        fed = main.apply_shared_pet_action(pet, "feed", now, 0)
        groomed = main.apply_shared_pet_action(pet, "groom", now, 0)

        self.assertEqual(fed["hunger"], 85)
        self.assertEqual(groomed["cleanliness"], 65)

    async def test_shared_pet_is_created_once_for_a_private_room(self):
        created = {}

        class Pets:
            async def update_one(self, query, update, upsert):
                self.asserted = (query, update, upsert)
                created.update(update["$setOnInsert"])

            async def find_one(self, query):
                return created

        with (
            patch.object(main, "require_world_room", new=AsyncMock(return_value="chat_alice_bob")),
            patch.object(main, "world_pet_collection", Pets()),
            patch.object(main, "manager", type(
                "Manager", (), {"broadcast_to_room": AsyncMock()}
            )()),
        ):
            result = await main.create_shared_pet(
                "bob",
                main.SharedPetCreateSchema(name="Mochi", species="rabbit"),
                "alice",
            )

        self.assertEqual(result["pet"]["name"], "Mochi")
        self.assertEqual(created["room"], "chat_alice_bob")
        self.assertEqual(created["experience"], 0)

    async def test_shared_pet_action_updates_shared_progress_and_enforces_cooldown(self):
        updated = {
            "name": "Mochi",
            "species": "rabbit",
            "created_by": "alice",
            "created_at": main.datetime.datetime.now(main.datetime.timezone.utc),
            "last_updated": main.datetime.datetime.now(main.datetime.timezone.utc),
            "experience": 8,
            "affection": 1,
            "interactions": 1,
            "last_action": "play",
            "hunger": 80,
            "energy": 60,
            "happiness": 75,
            "cleanliness": 90,
        }
        calls = 0
        read_calls = 0
        now = main.datetime.datetime.now(main.datetime.timezone.utc)
        account_key = main.hashlib.sha256(b"alice").hexdigest()

        class Pets:
            async def find_one_and_update(self, query, update, return_document):
                nonlocal calls
                calls += 1
                self.query = query
                self.update = update
                return updated if calls == 1 else None

            async def find_one(self, query, projection=None):
                nonlocal read_calls
                read_calls += 1
                if read_calls == 1:
                    return {
                        "room": "chat_alice_bob",
                        "created_at": now - main.datetime.timedelta(hours=1),
                        "last_updated": now - main.datetime.timedelta(hours=1),
                        "hunger": 80,
                        "energy": 60,
                        "happiness": 75,
                        "cleanliness": 90,
                    }
                return {"last_actions": {account_key: now}}

        with (
            patch.object(main, "require_world_room", new=AsyncMock(return_value="chat_alice_bob")),
            patch.object(main, "world_pet_collection", Pets()),
            patch.object(main, "manager", type(
                "Manager", (), {"broadcast_to_room": AsyncMock()}
            )()),
        ):
            pets = main.world_pet_collection
            result = await main.interact_with_shared_pet(
                "bob", main.SharedPetActionSchema(action="play"), "alice"
            )
            with self.assertRaises(HTTPException) as cooldown:
                await main.interact_with_shared_pet(
                    "bob", main.SharedPetActionSchema(action="feed"), "alice"
                )

        self.assertEqual(result["pet"]["experience"], 8)
        self.assertEqual(result["pet"]["affection"], 1)
        self.assertEqual(cooldown.exception.status_code, 429)
        cooldown_filters = pets.query["$and"][1]["$or"]
        self.assertTrue(any(
            "last_actions." in key
            for condition in cooldown_filters
            for key in condition
        ))

    async def test_shared_pet_cannot_be_woken_for_play_or_feeding(self):
        now = main.datetime.datetime.now(main.datetime.timezone.utc)

        class Pets:
            async def find_one(self, query, projection=None):
                return {
                    "room": "chat_alice_bob",
                    "created_at": now,
                    "last_updated": now,
                    "timezone_offset_minutes": -480,
                    "hunger": 80,
                    "energy": 90,
                    "happiness": 80,
                    "cleanliness": 90,
                }

            async def find_one_and_update(self, query, update, return_document):
                raise AssertionError("A sleeping pet must not be updated by disruptive actions.")

        with (
            patch.object(main, "require_world_room", new=AsyncMock(return_value="chat_alice_bob")),
            patch.object(main, "world_pet_collection", Pets()),
        ):
            with self.assertRaises(HTTPException) as sleeping:
                await main.interact_with_shared_pet(
                    "bob",
                    main.SharedPetActionSchema(action="play"),
                    "alice",
                )

        self.assertEqual(sleeping.exception.status_code, 409)

    async def test_completed_game_is_recorded_once_for_the_pair(self):
        class Games:
            def __init__(self):
                self.documents = {}

            async def insert_one(self, document):
                if document["_id"] in self.documents:
                    from pymongo.errors import DuplicateKeyError

                    raise DuplicateKeyError("duplicate match")
                self.documents[document["_id"]] = document

        games = Games()
        with patch.object(main, "world_game_collection", games):
            await main.record_world_game("match-1", ("alice", "bob"))
            await main.record_world_game("match-1", ("alice", "bob"))

        self.assertEqual(len(games.documents), 1)
        self.assertEqual(games.documents["match-1"]["room"], "chat_alice_bob")


class PerspectiveTopicTests(unittest.TestCase):
    def test_perspective_schema_trims_and_rejects_blank_required_fields(self):
        topic = main.PerspectiveTopicSchema(
            title="  Work or study? ",
            situation="  A shared situation. ",
            initial_thought="  Unsure. ",
        )
        self.assertEqual(topic.title, "Work or study?")
        self.assertEqual(topic.situation, "A shared situation.")
        self.assertEqual(topic.initial_thought, "Unsure.")
        with self.assertRaises(ValidationError):
            main.PerspectiveTopicSchema(title="  ", situation="x", initial_thought="y")
        with self.assertRaises(ValidationError):
            main.PerspectiveResponseSchema(answer="  ")

    def test_assignments_cover_members_and_perspective_map_groups_explicit_inputs(self):
        members = ["alice", "bob", "carol"]
        roles = main.assign_perspective_roles(members)
        self.assertEqual(set(roles), set(members))
        self.assertRegex(main.perspective_response_key("alice.smith"), r"^[0-9a-f]{64}$")

        result = main.build_perspective_map(
            {
                "alice": {
                    "answer": "Ưu tiên việc học và mục tiêu dài hạn.",
                    "direction": "Tìm phương án dung hòa",
                },
                "bob": {
                    "answer": "Việc học cần được ưu tiên trong kế hoạch.",
                    "direction": "tìm phương án dung hòa",
                },
                "carol": {
                    "answer": "Cần cân nhắc chi phí và thu nhập.",
                    "direction": "Tiếp tục làm thêm",
                },
            },
            roles,
        )

        self.assertIn("học", [item["word"] for item in result["common_words"]])
        self.assertEqual(len(result["directions"]), 2)
        shared = next(item for item in result["directions"] if len(item["roles"]) == 2)
        self.assertEqual(len(shared["roles"]), 2)

    def test_active_topics_hide_other_members_responses_until_reveal(self):
        now = main.datetime.datetime.now(main.datetime.timezone.utc)
        topic = {
            "_id": "topic-1",
            "title": "Work or study?",
            "situation": "A shared situation.",
            "creator": "alice",
            "members": ["alice", "bob"],
            "roles": {
                "alice": {"name": "Student", "prompt": "Think as the student."},
                "bob": {"name": "Family", "prompt": "Think as family."},
            },
            "responses": {
                main.perspective_response_key("alice"): {
                    "answer": "Focus on studies.",
                    "assumption": "",
                    "direction": "",
                },
            },
            "initial_thought": "I am unsure.",
            "status": "active",
            "created_at": now,
        }

        for username in ("alice", "bob"):
            result = main.present_perspective_topic(topic, username)
            self.assertNotIn("perspectives", result)
            if username == "alice":
                self.assertEqual(result["initial_thought"], "I am unsure.")
                self.assertEqual(result["own_response"]["answer"], "Focus on studies.")
            else:
                self.assertNotIn("initial_thought", result)
                self.assertNotIn("own_response", result)

        topic["responses"][main.perspective_response_key("bob")] = {
            "answer": "Keep working.",
            "assumption": "",
            "direction": "",
        }
        topic["status"] = "revealed"
        result = main.present_perspective_topic(topic, "bob")
        self.assertEqual(result["initial_thought"], "I am unsure.")
        self.assertEqual(len(result["perspectives"]), 2)


class PerspectiveTopicApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_responses_stay_private_until_every_group_member_submits(self):
        class Cursor:
            def __init__(self, documents):
                self.documents = documents

            def sort(self, *_):
                return self

            def limit(self, *_):
                return self

            async def to_list(self, length):
                return self.documents[:length]

        class Topics:
            def __init__(self):
                self.documents = {}

            async def insert_one(self, topic):
                self.documents[topic["_id"]] = topic

            async def find_one(self, query):
                topic = self.documents.get(query["_id"])
                if topic and topic["room"] == query["room"]:
                    return topic
                return None

            def find(self, query):
                return Cursor([
                    topic for topic in self.documents.values()
                    if topic["room"] == query["room"]
                ])

            async def update_one(self, query, update):
                topic = await self.find_one(query)
                if not topic or topic["status"] != query.get("status", topic["status"]):
                    return type("UpdateResult", (), {"matched_count": 0})()
                for path, value in update["$set"].items():
                    if path.startswith("responses."):
                        topic["responses"][path.removeprefix("responses.")] = value
                    else:
                        topic[path] = value
                return type("UpdateResult", (), {"matched_count": 1})()

        class Groups:
            async def find_one(self, query):
                if query["_id"] == "group_demo" and query["members"] in {"alice.smith", "bob"}:
                    return {"_id": "group_demo", "members": ["alice.smith", "bob"]}
                return None

        class Database:
            def __getitem__(self, name):
                if name != "groups":
                    raise AssertionError(name)
                return Groups()

        topics = Topics()
        roles = {
            "alice.smith": {"name": "Student", "prompt": "Think as the student."},
            "bob": {"name": "Family", "prompt": "Think as family."},
        }
        with (
            patch.object(main, "database", Database()),
            patch.object(main, "perspective_topic_collection", topics),
            patch.object(main, "assign_perspective_roles", return_value=roles),
        ):
            created = await main.create_perspective_topic(
                "group_demo",
                main.PerspectiveTopicSchema(
                    title="Work or study?",
                    situation="A shared situation.",
                    initial_thought="I am unsure.",
                ),
                "alice.smith",
            )
            private_view = await main.get_perspective_topics("group_demo", "bob")
            self.assertEqual(private_view[0]["submitted_count"], 0)
            self.assertNotIn("initial_thought", private_view[0])

            first = await main.submit_perspective_response(
                "group_demo",
                created["id"],
                main.PerspectiveResponseSchema(answer="Focus on studies."),
                "alice.smith",
            )
            self.assertEqual(first["status"], "active")
            self.assertNotIn("perspectives", first)

            private_view = await main.get_perspective_topics("group_demo", "bob")
            self.assertEqual(private_view[0]["submitted_count"], 1)
            self.assertNotIn("perspectives", private_view[0])

            revealed = await main.submit_perspective_response(
                "group_demo",
                created["id"],
                main.PerspectiveResponseSchema(answer="Keep working."),
                "bob",
            )
            self.assertEqual(revealed["status"], "revealed")
            self.assertEqual(len(revealed["perspectives"]), 2)
            self.assertEqual(revealed["initial_thought"], "I am unsure.")


class GroupChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_group_schema_normalizes_name_and_rejects_invalid_members(self):
        group = main.GroupCreateSchema(name="  Study group  ", members=["bob"])
        self.assertEqual(group.name, "Study group")
        with self.assertRaises(ValidationError):
            main.GroupCreateSchema(name="   ", members=["bob"])
        with self.assertRaises(ValidationError):
            main.GroupCreateSchema(name="Friends", members=["bad username"])

    async def test_group_membership_is_checked_against_group_document(self):
        class Groups:
            async def find_one(self, query, projection):
                return {"_id": query["_id"]} if query["members"] == "alice" else None

        class Database:
            def __getitem__(self, collection):
                self.assert_group_collection(collection)
                return Groups()

            @staticmethod
            def assert_group_collection(collection):
                if collection != "groups":
                    raise AssertionError(collection)

        with patch.object(main, "database", Database()):
            self.assertTrue(await main.is_room_member("group_123", "alice"))
            self.assertFalse(await main.is_room_member("group_123", "eve"))

    async def test_create_group_checks_registered_members_and_persists_group(self):
        inserted = []

        class Cursor:
            async def to_list(self, length):
                return [{"username": "alice"}, {"username": "bob"}]

        class Users:
            def find(self, query, projection):
                self.query = query
                return Cursor()

        class Groups:
            async def insert_one(self, document):
                inserted.append(document)

        class Database:
            def __getitem__(self, collection):
                if collection != "groups":
                    raise AssertionError(collection)
                return Groups()

        with patch.object(main, "user_collection", Users()), patch.object(main, "database", Database()):
            result = await main.create_group(
                main.GroupCreateSchema(name="Study group", members=["bob", "bob"]),
                "alice",
            )

        self.assertEqual(result["members"], ["bob", "alice"])
        self.assertEqual(len(inserted), 1)
        self.assertEqual(inserted[0]["name"], "Study group")

    async def test_create_group_rejects_unknown_accounts(self):
        class Cursor:
            async def to_list(self, length):
                return [{"username": "alice"}]

        class Users:
            def find(self, query, projection):
                return Cursor()

        with patch.object(main, "user_collection", Users()):
            with self.assertRaises(HTTPException) as error:
                await main.create_group(
                    main.GroupCreateSchema(name="Study group", members=["bob"]),
                    "alice",
                )
        self.assertEqual(error.exception.status_code, 400)

    async def test_group_websocket_persists_and_broadcasts_chat_messages(self):
        room = "group_123"
        token = main.create_access_token("alice")

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self):
                self.events = []
                self.incoming = [{"type": "chat", "content": "Hello group"}]
                self.accepted = False

            async def accept(self, subprotocol):
                self.accepted = subprotocol == "chat"

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Groups:
            async def find_one(self, query, projection):
                return {"_id": room} if query["members"] == "alice" else None

        class Database:
            def __getitem__(self, collection):
                if collection != "groups":
                    raise AssertionError(collection)
                return Groups()

        class Users:
            async def find_one(self, query, projection):
                return {"username": "alice"}

        class Messages:
            def __init__(self):
                self.inserted = []

            async def insert_one(self, message):
                self.inserted.append(message)
                return type("InsertResult", (), {"inserted_id": "message-1"})()

        socket = FakeSocket()
        messages = Messages()
        with (
            patch.object(main, "database", Database()),
            patch.object(main, "user_collection", Users()),
            patch.object(main, "message_collection", messages),
            patch.object(main, "manager", main.ConnectionManager()),
        ):
            await main.websocket_endpoint(socket, room, "alice")

        self.assertTrue(socket.accepted)
        self.assertEqual(messages.inserted[0]["room"], room)
        self.assertEqual(messages.inserted[0]["content"], "Hello group")
        self.assertTrue(any(event.get("content") == "Hello group" for event in socket.events))

    async def test_websocket_reactions_are_persisted_toggled_and_broadcast(self):
        room = "group_123"
        message_id = str(main.ObjectId())
        token = main.create_access_token("alice")

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self):
                self.events = []
                self.incoming = [
                    {"type": "reaction", "message_id": message_id, "emoji": "👍"},
                    {"type": "reaction", "message_id": message_id, "emoji": "👍"},
                ]

            async def accept(self, subprotocol):
                self.accepted = subprotocol == "chat"

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Groups:
            async def find_one(self, query, projection):
                return {"_id": room} if query["members"] == "alice" else None

        class Database:
            def __getitem__(self, collection):
                if collection != "groups":
                    raise AssertionError(collection)
                return Groups()

        class Users:
            async def find_one(self, query, projection):
                return {"username": "alice"}

        class Messages:
            def __init__(self):
                self.document = {
                    "_id": main.ObjectId(message_id),
                    "room": room,
                    "sender": "bob",
                    "content": "Hello",
                    "is_deleted": False,
                    "reactions": {},
                }

            async def find_one(self, query, projection=None):
                if query["_id"] == self.document["_id"] and query["room"] == room:
                    return self.document
                return None

            async def update_one(self, query, update):
                if query["_id"] != self.document["_id"]:
                    return type("UpdateResult", (), {"matched_count": 0})()
                for path, value in update.get("$set", {}).items():
                    key = path.removeprefix("reactions.")
                    self.document["reactions"][key] = value
                for path in update.get("$unset", {}):
                    self.document["reactions"].pop(path.removeprefix("reactions."), None)
                return type("UpdateResult", (), {"matched_count": 1})()

        socket = FakeSocket()
        messages = Messages()
        with (
            patch.object(main, "database", Database()),
            patch.object(main, "user_collection", Users()),
            patch.object(main, "message_collection", messages),
            patch.object(main, "manager", main.ConnectionManager()),
        ):
            await main.websocket_endpoint(socket, room, "alice")

        updates = [event for event in socket.events if event.get("type") == "reaction_update"]
        self.assertEqual(len(updates), 2)
        self.assertEqual(
            updates[0]["reactions"],
            [{"emoji": "👍", "count": 1, "users": ["alice"]}],
        )
        self.assertEqual(updates[1]["reactions"], [])
        self.assertEqual(messages.document["reactions"], {})


class UploadTests(unittest.IsolatedAsyncioTestCase):
    class FakeUpload:
        def __init__(self, content, content_type="image/png"):
            self.content = content
            self.content_type = content_type
            self.closed = False

        async def read(self, size):
            chunk, self.content = self.content[:size], self.content[size:]
            return chunk

        async def close(self):
            self.closed = True

    def request(self, headers=None):
        return Request({
            "type": "http",
            "method": "POST",
            "path": "/api/upload",
            "headers": headers or [],
            "query_string": b"",
            "server": ("test", 8000),
            "client": ("test", 1234),
            "scheme": "http",
            "http_version": "1.1",
        })

    async def test_upload_saves_content_with_server_selected_extension(self):
        content = b"\x89PNG\r\n\x1a\nvalid"
        upload = self.FakeUpload(content)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(main, "UPLOAD_DIR", Path(directory)):
                response = await main.upload_file(self.request(), upload, "alice")
                saved_file = Path(directory) / Path(response["url"]).name
                self.assertEqual(saved_file.read_bytes(), content)
                self.assertTrue(saved_file.name.endswith(".png"))
        self.assertEqual(response["type"], "image")
        self.assertTrue(upload.closed)

    async def test_upload_rejects_spoofed_content_and_closes_file(self):
        upload = self.FakeUpload(b"not an image")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(main, "UPLOAD_DIR", Path(directory)):
                with self.assertRaises(HTTPException) as error:
                    await main.upload_file(self.request(), upload, "alice")
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(error.exception.status_code, 400)
        self.assertTrue(upload.closed)

    async def test_upload_rejects_oversized_request_before_writing(self):
        upload = self.FakeUpload(b"")
        request = self.request([(b"content-length", str(main.MAX_UPLOAD_BYTES + 1024 * 1024 + 1).encode())])
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(main, "UPLOAD_DIR", Path(directory)):
                with self.assertRaises(HTTPException) as error:
                    await main.upload_file(request, upload, "alice")
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(error.exception.status_code, 413)
        self.assertTrue(upload.closed)

    async def test_upload_rejects_oversized_file_without_content_length(self):
        upload = self.FakeUpload(b"\x89PNG\r\n\x1a\n" + b"x" * 16)
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(main, "UPLOAD_DIR", Path(directory)),
                patch.object(main, "MAX_UPLOAD_BYTES", 16),
            ):
                with self.assertRaises(HTTPException) as error:
                    await main.upload_file(self.request(), upload, "alice")
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(error.exception.status_code, 413)
        self.assertTrue(upload.closed)

    async def test_uploaded_media_requires_chat_membership(self):
        filename = f"{'a' * 32}.png"

        class Users:
            async def find_one(self, *_):
                return None

        class Messages:
            async def find_one(self, query, projection):
                self.query = query
                return {"room": "group_123"}

        with tempfile.TemporaryDirectory() as directory:
            file_path = Path(directory) / filename
            file_path.write_bytes(b"png")
            with (
                patch.object(main, "UPLOAD_DIR", Path(directory)),
                patch.object(main, "user_collection", Users()),
                patch.object(main, "message_collection", Messages()),
                patch.object(main, "is_room_member", new=AsyncMock(return_value=False)),
            ):
                with self.assertRaises(HTTPException) as error:
                    await main.get_uploaded_file(filename, "outsider")
        self.assertEqual(error.exception.status_code, 404)

    async def test_uploaded_media_returns_private_no_store_response_for_member(self):
        filename = f"{'b' * 32}.png"

        class Users:
            async def find_one(self, *_):
                return None

        class Messages:
            async def find_one(self, query, projection):
                return {"room": "group_123"}

        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / filename).write_bytes(b"png")
            with (
                patch.object(main, "UPLOAD_DIR", Path(directory)),
                patch.object(main, "user_collection", Users()),
                patch.object(main, "message_collection", Messages()),
                patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            ):
                response = await main.get_uploaded_file(filename, "alice")
        self.assertEqual(response.media_type, "image/png")
        self.assertEqual(response.headers["cache-control"], "private, no-store")

    async def test_uploaded_avatar_is_available_to_authenticated_users(self):
        filename = f"{'c' * 32}.png"

        class Users:
            async def find_one(self, query, projection):
                self.query = query
                return {"username": "alice"}

        class Messages:
            async def find_one(self, *_):
                raise AssertionError("Avatar uploads should not require a chat message.")

        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / filename).write_bytes(b"png")
            with (
                patch.object(main, "UPLOAD_DIR", Path(directory)),
                patch.object(main, "user_collection", Users()),
                patch.object(main, "message_collection", Messages()),
                patch.object(main, "is_room_member", new=AsyncMock()) as is_room_member,
            ):
                response = await main.get_uploaded_file(filename, "bob")
        self.assertEqual(response.media_type, "image/png")
        is_room_member.assert_not_awaited()

    async def test_api_routes_are_registered_before_frontend_fallback(self):
        route_names = [getattr(route, "name", "") for route in main.app.routes]
        frontend_mount = route_names.index("frontend")
        route_paths = [getattr(route, "path", "") for route in main.app.routes]
        self.assertLess(route_paths.index("/api/groups"), frontend_mount)
        self.assertLess(route_paths.index("/api/upload"), frontend_mount)
        self.assertLess(route_paths.index("/uploads/{filename}"), frontend_mount)


class SharedMusicTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_chat_forwards_valid_music_invites_without_persisting_them(self):
        token = main.create_access_token("alice")

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self):
                self.events = []
                self.incoming = [
                    {
                        "type": "music_sync",
                        "action": "invite",
                        "video_id": "abcdefghijk",
                        "playlist_id": "",
                        "title": "Shared video",
                        "position": 3.5,
                        "playback_state": "playing",
                    },
                    {
                        "type": "music_sync",
                        "action": "invite",
                        "video_id": "abcdefghijk",
                        "playlist_id": "",
                        "title": "Shared video",
                        "position": 3.5,
                        "playback_state": "playing",
                    },
                    {
                        "type": "music_sync",
                        "action": "state",
                        "video_id": "bad",
                        "position": 0,
                        "playback_state": "playing",
                    },
                ]

            async def accept(self, subprotocol):
                pass

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Users:
            async def find_one(self, query, projection):
                return {"username": "alice"}

        socket = FakeSocket()
        manager = main.ConnectionManager()
        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", manager),
            patch.object(
                manager,
                "online_users",
                new=AsyncMock(side_effect=[["alice"], ["alice", "bob"], ["alice"]]),
            ),
        ):
            await main.websocket_endpoint(socket, "chat_alice_bob", "alice")

        invitation = next(event for event in socket.events if event.get("type") == "music_sync")
        self.assertEqual(invitation["action"], "invite")
        self.assertEqual(invitation["sender"], "alice")
        self.assertEqual(invitation["video_id"], "abcdefghijk")
        self.assertEqual(invitation["position"], 3.5)
        self.assertTrue(any(
            event.get("message", "").startswith("Cần có ít nhất một thành viên đang mở cuộc trò chuyện")
            for event in socket.events
            if event.get("type") == "error"
        ))
        self.assertTrue(any(event.get("type") == "error" for event in socket.events))

    async def test_private_chat_forwards_playback_state_and_rejects_invalid_timing(self):
        token = main.create_access_token("bob")

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self):
                self.events = []
                self.incoming = [
                    {
                        "type": "music_sync",
                        "action": "state",
                        "video_id": "abcdefghijk",
                        "playlist_id": "",
                        "title": "Shared video",
                        "position": 42,
                        "playback_state": "paused",
                    },
                    {
                        "type": "music_sync",
                        "action": "state",
                        "video_id": "abcdefghijk",
                        "playlist_id": "",
                        "title": "Shared video",
                        "position": float("inf"),
                        "playback_state": "playing",
                    },
                ]

            async def accept(self, subprotocol):
                pass

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Users:
            async def find_one(self, query, projection):
                return {"username": "bob"}

        socket = FakeSocket()
        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", main.ConnectionManager()),
        ):
            await main.websocket_endpoint(socket, "chat_alice_bob", "bob")

        state = next(event for event in socket.events if event.get("type") == "music_sync")
        self.assertEqual(state["playback_state"], "paused")
        self.assertEqual(state["position"], 42)
        self.assertTrue(any(event.get("type") == "error" for event in socket.events))

    async def test_group_rooms_broadcast_shared_music_to_connected_members(self):
        token = main.create_access_token("alice")

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self):
                self.events = []
                self.incoming = [
                    {
                        "type": "music_sync",
                        "action": "invite",
                        "video_id": "abcdefghijk",
                        "playlist_id": "",
                        "title": "Group watch party",
                        "position": 5,
                        "playback_state": "playing",
                    },
                    {
                        "type": "music_sync",
                        "action": "state",
                        "video_id": "invalid",
                        "playlist_id": "",
                        "title": "Group watch party",
                        "position": 5,
                        "playback_state": "playing",
                    },
                ]

            async def accept(self, subprotocol):
                pass

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Users:
            async def find_one(self, query, projection):
                return {"username": "alice"}

        class Groups:
            async def find_one(self, query, projection):
                return {"_id": query["_id"]}

        class Database:
            def __getitem__(self, collection):
                if collection != "groups":
                    raise AssertionError(collection)
                return Groups()

        socket = FakeSocket()
        manager = main.ConnectionManager()
        manager.online_users = AsyncMock(side_effect=[["alice"], ["alice", "bob"]])
        manager.broadcast_to_room = AsyncMock()
        with (
            patch.object(main, "database", Database()),
            patch.object(main, "user_collection", Users()),
            patch.object(main, "manager", manager),
        ):
            await main.websocket_endpoint(socket, "group_test", "alice")

        shared_event = next(
            call.args[1]
            for call in manager.broadcast_to_room.await_args_list
            if call.args[1].get("type") == "music_sync"
        )
        self.assertEqual(shared_event["action"], "invite")
        self.assertEqual(shared_event["sender"], "alice")
        self.assertEqual(shared_event["video_id"], "abcdefghijk")
        self.assertTrue(any(event.get("type") == "error" for event in socket.events))
        self.assertFalse(any(event.get("type") == "music_sync" for event in socket.events))


class WebRTCCallManagerTests(unittest.IsolatedAsyncioTestCase):
    async def test_call_participants_are_limited_and_signals_are_peer_scoped(self):
        sessions = main.WebRTCCallManager()
        call_id = "4f835e84-4f28-486f-a2ea-fbe5b23a192a"

        self.assertTrue(await sessions.start("group_room", call_id, "alice"))
        for username in ("bob", "carol", "david"):
            joined, _ = await sessions.join("group_room", call_id, username)
            self.assertTrue(joined)

        joined, participants = await sessions.join("group_room", call_id, "eve")
        self.assertFalse(joined)
        self.assertEqual(len(participants), 4)
        self.assertTrue(await sessions.can_signal("group_room", call_id, "alice", "bob"))
        self.assertFalse(await sessions.can_signal("group_room", call_id, "alice", "eve"))
        self.assertFalse(await sessions.can_signal("another_room", call_id, "alice", "bob"))

    async def test_invite_reaches_user_opening_another_room(self):
        # Người nhận lời mời thường không mở sẵn đúng cuộc trò chuyện:
        # send_to_user_anywhere phải tới được kết nối của họ ở phòng khác.
        manager = main.ConnectionManager()
        sent = []

        class FakeSocket:
            async def send_json(self, event):
                sent.append(event)

        manager.rooms = {
            "gold-signals": {"bob": {FakeSocket()}},
            "chat_alice_bob": {"alice": {FakeSocket()}},
        }
        event = {"type": "call_signal", "action": "invite", "room": "chat_alice_bob"}
        self.assertTrue(await manager.send_to_user_anywhere("bob", event))
        self.assertEqual(sent, [event])
        self.assertFalse(await manager.send_to_user_anywhere("carol", event))

    async def test_call_session_closes_after_last_participant_leaves(self):
        sessions = main.WebRTCCallManager()
        call_id = "d378c706-7979-48b2-8484-f2684333f989"
        await sessions.start("chat_alice_bob", call_id, "alice")
        await sessions.join("chat_alice_bob", call_id, "bob")

        left, participants, _ = await sessions.leave("chat_alice_bob", call_id, "alice")
        self.assertTrue(left)
        self.assertEqual(participants, ["bob"])
        self.assertTrue(await sessions.exists("chat_alice_bob", call_id))

        left, participants, _ = await sessions.leave("chat_alice_bob", call_id, "bob")
        self.assertTrue(left)
        self.assertEqual(participants, [])
        self.assertFalse(await sessions.exists("chat_alice_bob", call_id))

    async def test_pending_invite_only_for_recipients_and_expires(self):
        sessions = main.WebRTCCallManager()
        call_id = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
        room = "group_room"
        await sessions.start(room, call_id, "alice")
        self.assertTrue(
            await sessions.remember_invite(
                room, call_id, "alice", {"bob", "carol", "alice"}, now=1000.0
            )
        )

        bob_events = await sessions.pending_invites_for("bob", now=1010.0)
        self.assertEqual(len(bob_events), 1)
        self.assertEqual(bob_events[0]["sender"], "alice")
        self.assertEqual(bob_events[0]["room"], room)
        self.assertEqual(bob_events[0]["expires_in_ms"], 35000)
        self.assertEqual(len(await sessions.pending_invites_for("carol", now=1010.0)), 1)
        # Người gọi và người ngoài phòng không nhận lời mời đang chờ.
        self.assertEqual(await sessions.pending_invites_for("alice", now=1010.0), [])
        self.assertEqual(await sessions.pending_invites_for("eve", now=1010.0), [])
        # Hết hạn 45 giây thì không gửi lại nữa.
        self.assertEqual(await sessions.pending_invites_for("bob", now=1045.0), [])
        self.assertEqual(await sessions.pending_invites_for("carol", now=1046.0), [])

    async def test_pending_invite_cleared_on_join_reject_and_caller_leave(self):
        sessions = main.WebRTCCallManager()
        call_id = "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"
        room = "group_room"
        await sessions.start(room, call_id, "alice")
        await sessions.remember_invite(room, call_id, "alice", {"bob", "carol", "david"})

        # Bob bắt máy: chỉ pending của Bob bị xóa.
        joined, _ = await sessions.join(room, call_id, "bob")
        self.assertTrue(joined)
        self.assertEqual(await sessions.pending_invites_for("bob"), [])
        self.assertEqual(len(await sessions.pending_invites_for("carol")), 1)

        # Carol từ chối: pending của Carol bị xóa, David vẫn còn.
        await sessions.clear_pending(room, call_id, "carol")
        self.assertEqual(await sessions.pending_invites_for("carol"), [])
        self.assertEqual(len(await sessions.pending_invites_for("david")), 1)

        # Thành viên thường rời đi không hủy lời mời của người còn lại,
        # nhưng người gọi rời đi thì xóa hết và trả danh sách cần báo hủy.
        _, _, notify = await sessions.leave(room, call_id, "bob")
        self.assertEqual(notify, set())
        self.assertEqual(len(await sessions.pending_invites_for("david")), 1)
        _, _, notify = await sessions.leave(room, call_id, "alice")
        self.assertEqual(notify, {"david"})
        self.assertEqual(await sessions.pending_invites_for("david"), [])

    def _call_endpoint_socket(self, username, incoming=(), block_after=False):
        token = main.create_access_token(username)

        class FakeSocket:
            def __init__(self):
                self.headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}
                self.events = []
                self.incoming = list(incoming)

            async def accept(self, subprotocol):
                pass

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                if block_after:
                    await asyncio.sleep(3600)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        return FakeSocket()

    async def test_offline_recipient_gets_invite_when_inbox_connects(self):
        # Bob offline lúc Alice gọi, online trong hạn 45 giây: inbox vừa
        # mở phải nhận lại lời mời. Carol (người ngoài) thì không. Sau khi
        # Bob từ chối, kết nối lại cũng không nhận lại nữa.
        room = "chat_alice_bob"
        call_id = "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed"
        manager = main.ConnectionManager()
        calls = main.WebRTCCallManager()

        class Users:
            async def find_one(self, query, projection):
                return {"username": query.get("username", "alice")}

        alice = self._call_endpoint_socket("alice", [{
            "type": "call_signal",
            "action": "invite",
            "call_id": call_id,
            "target": "bob",
        }], block_after=True)
        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", manager),
            patch.object(main, "call_manager", calls),
        ):
            alice_task = asyncio.create_task(
                main.websocket_endpoint(alice, room, "alice")
            )
            try:
                for _ in range(100):
                    if await calls.pending_invites_for("bob"):
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(len(await calls.pending_invites_for("bob")), 1)

                carol = self._call_endpoint_socket("carol")
                await main.websocket_endpoint(carol, "inbox_carol", "carol")
                self.assertFalse(
                    any(event.get("action") == "invite" for event in carol.events)
                )

                bob = self._call_endpoint_socket("bob", [{
                    "type": "call_signal",
                    "action": "reject",
                    "call_id": call_id,
                    "room": room,
                }])
                await main.websocket_endpoint(bob, "inbox_bob", "bob")
                invites = [
                    event for event in bob.events if event.get("action") == "invite"
                ]
                self.assertEqual(len(invites), 1)
                self.assertEqual(invites[0]["sender"], "alice")
                self.assertEqual(invites[0]["room"], room)
                self.assertLessEqual(
                    invites[0]["expires_in_ms"],
                    main.CALL_INVITE_TTL_SECONDS * 1000,
                )

                # Đã từ chối: inbox kết nối lại không gửi lại lời mời.
                bob_again = self._call_endpoint_socket("bob")
                await main.websocket_endpoint(bob_again, "inbox_bob", "bob")
                self.assertFalse(
                    any(
                        event.get("action") == "invite"
                        for event in bob_again.events
                    )
                )
            finally:
                alice_task.cancel()
                try:
                    await alice_task
                except asyncio.CancelledError:
                    pass

    async def test_expired_pending_invite_is_not_resent_on_inbox_connect(self):
        room = "chat_alice_bob"
        call_id = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"
        calls = main.WebRTCCallManager()
        await calls.start(room, call_id, "alice")
        await calls.remember_invite(
            room,
            call_id,
            "alice",
            {"bob"},
            now=main.time.monotonic() - main.CALL_INVITE_TTL_SECONDS - 1,
        )

        class Users:
            async def find_one(self, query, projection):
                return {"username": query.get("username", "bob")}

        bob = self._call_endpoint_socket("bob")
        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", main.ConnectionManager()),
            patch.object(main, "call_manager", calls),
        ):
            await main.websocket_endpoint(bob, "inbox_bob", "bob")
        self.assertFalse(
            any(event.get("action") == "invite" for event in bob.events)
        )

    async def test_caller_leave_clears_pending_and_notifies_ringing_user(self):
        room = "chat_alice_bob"
        call_id = "6ba7b811-9dad-11d1-80b4-00c04fd430c8"
        manager = main.ConnectionManager()
        calls = main.WebRTCCallManager()
        # Bob đang reo ở kênh inbox (phòng khác phòng gọi).
        bob = self._call_endpoint_socket("bob")
        await manager.connect("inbox_bob", "bob", bob)

        class Users:
            async def find_one(self, query, projection):
                return {"username": query.get("username", "alice")}

        alice = self._call_endpoint_socket("alice", [
            {
                "type": "call_signal",
                "action": "invite",
                "call_id": call_id,
                "target": "bob",
            },
            {"type": "call_signal", "action": "leave", "call_id": call_id},
        ], block_after=True)
        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", manager),
            patch.object(main, "call_manager", calls),
        ):
            alice_task = asyncio.create_task(
                main.websocket_endpoint(alice, room, "alice")
            )
            try:
                for _ in range(100):
                    if any(
                        event.get("action") == "peer_left" for event in bob.events
                    ):
                        break
                    await asyncio.sleep(0.01)
                self.assertTrue(
                    any(event.get("action") == "invite" for event in bob.events)
                )
                self.assertTrue(
                    any(event.get("action") == "peer_left" for event in bob.events)
                )
                self.assertEqual(await calls.pending_invites_for("bob"), [])
            finally:
                alice_task.cancel()
                try:
                    await alice_task
                except asyncio.CancelledError:
                    pass

    async def test_call_endpoint_rejects_signaling_to_nonparticipants(self):
        token = main.create_access_token("alice")

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self):
                self.events = []
                self.incoming = [
                    {
                        "type": "call_signal",
                        "action": "invite",
                        "call_id": "36f0651e-1ddb-4710-a938-c11a86b5ac4e",
                    },
                    {
                        "type": "call_signal",
                        "action": "offer",
                        "call_id": "36f0651e-1ddb-4710-a938-c11a86b5ac4e",
                        "target": "bob",
                        "description": {"type": "offer", "sdp": "v=0"},
                    },
                ]

            async def accept(self, subprotocol):
                pass

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Users:
            async def find_one(self, query, projection):
                return {"username": "alice"}

        socket = FakeSocket()
        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", main.ConnectionManager()),
            patch.object(main, "call_manager", main.WebRTCCallManager()),
        ):
            await main.websocket_endpoint(socket, "chat_alice_bob", "alice")

        self.assertTrue(any(event.get("action") == "invite" for event in socket.events))
        self.assertTrue(any(event.get("type") == "error" for event in socket.events))
        self.assertFalse(any(event.get("action") == "offer" for event in socket.events))

    async def test_call_endpoint_relays_peer_offer_only_to_target(self):
        token = main.create_access_token("alice")
        call_id = "cf1e2563-6eb5-405b-a37b-c59c2cd0110b"

        class FakeSocket:
            headers = {"sec-websocket-protocol": f"bearer.{token}, chat"}

            def __init__(self, incoming=()):
                self.events = []
                self.incoming = list(incoming)

            async def accept(self, subprotocol):
                pass

            async def receive_json(self):
                if self.incoming:
                    return self.incoming.pop(0)
                raise main.WebSocketDisconnect()

            async def send_json(self, event):
                self.events.append(event)

            async def close(self, code, reason):
                self.close_code = code

        class Users:
            async def find_one(self, query, projection):
                return {"username": query.get("username", "alice")}

        room = "chat_alice_bob"
        manager = main.ConnectionManager()
        bob = FakeSocket()
        await manager.connect(room, "bob", bob)
        calls = main.WebRTCCallManager()
        await calls.start(room, call_id, "alice")
        await calls.join(room, call_id, "bob")
        alice = FakeSocket([{
            "type": "call_signal",
            "action": "offer",
            "call_id": call_id,
            "target": "bob",
            "description": {"type": "offer", "sdp": "v=0"},
        }])

        with (
            patch.object(main, "user_collection", Users()),
            patch.object(main, "is_room_member", new=AsyncMock(return_value=True)),
            patch.object(main, "manager", manager),
            patch.object(main, "call_manager", calls),
        ):
            await main.websocket_endpoint(alice, room, "alice")

        offers = [
            event for event in bob.events
            if event.get("type") == "call_signal" and event.get("action") == "offer"
        ]
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]["sender"], "alice")
        self.assertEqual(offers[0]["target"], "bob")
        self.assertFalse(any(event.get("type") == "call_signal" for event in alice.events))


class FakeWebSocket:
    def __init__(self):
        self.events = []
        self.close_code = None

    async def send_json(self, event):
        self.events.append(event)

    async def close(self, code, reason):
        self.close_code = code


class TetrisMatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_waiting_players_are_matched_and_game_result_is_broadcast(self):
        manager = main.TetrisMatchManager()
        alice = FakeWebSocket()
        bob = FakeWebSocket()

        await manager.join("alice", alice)
        await manager.join("bob", bob)

        alice_match = next(event for event in alice.events if event["type"] == "matched")
        bob_match = next(event for event in bob.events if event["type"] == "matched")
        self.assertEqual(alice_match["opponent"], "bob")
        self.assertEqual(bob_match["opponent"], "alice")
        self.assertEqual(alice_match["game_id"], bob_match["game_id"])

        await manager.update_score("alice", alice, 120)
        self.assertEqual(bob.events[-1], {"type": "opponent_score", "score": 120})
        await manager.finish("alice", alice, 150)
        self.assertEqual(alice.events[-1]["result"], "lose")
        self.assertEqual(bob.events[-1]["result"], "win")
        self.assertEqual(alice.close_code, 4000)
        self.assertEqual(manager.player_matches, {})

    async def test_disconnecting_player_gives_opponent_a_win(self):
        manager = main.TetrisMatchManager()
        alice = FakeWebSocket()
        bob = FakeWebSocket()
        await manager.join("alice", alice)
        await manager.join("bob", bob)

        await manager.leave("alice", alice)

        self.assertEqual(bob.events[-1]["result"], "win")
        self.assertEqual(bob.events[-1]["reason"], "opponent_disconnected")
        self.assertEqual(bob.close_code, 4001)

    async def test_same_account_cannot_join_matchmaking_twice(self):
        manager = main.TetrisMatchManager()
        first = FakeWebSocket()
        duplicate = FakeWebSocket()
        await manager.join("alice", first)
        await manager.join("alice", duplicate)

        self.assertEqual(duplicate.events[0]["type"], "error")
        self.assertEqual(duplicate.close_code, 4409)
        self.assertEqual(len(manager.waiting), 1)


class QuickGameMatchTests(unittest.IsolatedAsyncioTestCase):
    async def make_match(self, manager, game):
        alice = FakeWebSocket()
        bob = FakeWebSocket()
        await manager.join(game, "alice", alice)
        await manager.join(game, "bob", bob)
        return alice, bob

    async def test_gomoku_alternates_turns_and_detects_five_in_a_row(self):
        manager = main.QuickGameMatchManager()
        alice, bob = await self.make_match(manager, "gomoku")
        for column in range(5):
            await manager.handle("gomoku", "alice", alice, {"type": "move", "row": 0, "column": column})
            if column < 4:
                await manager.handle("gomoku", "bob", bob, {"type": "move", "row": 1, "column": column})
        alice_results = [event for event in alice.events if event["type"] == "result"]
        bob_results = [event for event in bob.events if event["type"] == "result"]
        self.assertEqual(alice_results[-1]["result"], "win")
        self.assertEqual(bob_results[-1]["result"], "lose")
        self.assertEqual(len(manager.matches), 0)

    async def test_rock_paper_scissors_hides_choice_until_both_choose(self):
        manager = main.QuickGameMatchManager()
        alice, bob = await self.make_match(manager, "rps")
        await manager.handle("rps", "alice", alice, {"type": "choice", "choice": "rock"})
        self.assertFalse(any(event["type"] == "round_result" for event in alice.events))
        await manager.handle("rps", "bob", bob, {"type": "choice", "choice": "scissors"})
        self.assertEqual(
            [event for event in alice.events if event["type"] == "round_result"][-1]["round_winner"],
            "alice",
        )
        await manager.handle("rps", "alice", alice, {"type": "choice", "choice": "rock"})
        await manager.handle("rps", "bob", bob, {"type": "choice", "choice": "scissors"})
        self.assertEqual([event for event in alice.events if event["type"] == "result"][-1]["result"], "win")
        self.assertEqual([event for event in bob.events if event["type"] == "result"][-1]["result"], "lose")

    async def test_duel_early_reaction_loses_round_and_opponent_wins(self):
        manager = main.QuickGameMatchManager()
        alice, bob = await self.make_match(manager, "duel")
        await manager.handle("duel", "alice", alice, {"type": "ready"})
        await manager.handle("duel", "bob", bob, {"type": "ready"})
        game_id = manager.player_matches[("duel", "alice")]
        task = manager.matches[game_id]["duel_task"]
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        await manager.handle("duel", "alice", alice, {"type": "react"})

        self.assertEqual(
            [event for event in bob.events if event["type"] == "round_result"][-1]["winner"],
            "bob",
        )
        self.assertTrue(any(event["type"] == "ready_required" for event in alice.events))

    async def test_gomoku_rejects_out_of_turn_and_occupied_cell_moves(self):
        manager = main.QuickGameMatchManager()
        alice, bob = await self.make_match(manager, "gomoku")
        await manager.handle("gomoku", "bob", bob, {"type": "move", "row": 0, "column": 0})
        self.assertEqual(bob.events[-1]["type"], "error")
        await manager.handle("gomoku", "alice", alice, {"type": "move", "row": 0, "column": 0})
        await manager.handle("gomoku", "bob", bob, {"type": "move", "row": 0, "column": 0})
        self.assertEqual(bob.events[-1]["type"], "error")
        self.assertEqual(manager.matches[manager.player_matches[("gomoku", "alice")]]["board"][0][0], "X")

    async def test_rock_paper_scissors_tied_round_does_not_award_a_point(self):
        manager = main.QuickGameMatchManager()
        alice, bob = await self.make_match(manager, "rps")
        await manager.handle("rps", "alice", alice, {"type": "choice", "choice": "paper"})
        await manager.handle("rps", "bob", bob, {"type": "choice", "choice": "paper"})
        result = [event for event in alice.events if event["type"] == "round_result"][-1]
        self.assertIsNone(result["round_winner"])
        self.assertEqual(result["your_round_wins"], 0)
        self.assertEqual(result["opponent_round_wins"], 0)

    async def test_duel_reaction_wins_round_and_two_rounds_win_match(self):
        manager = main.QuickGameMatchManager()
        alice, bob = await self.make_match(manager, "duel")
        for _ in range(2):
            await manager.handle("duel", "alice", alice, {"type": "ready"})
            await manager.handle("duel", "bob", bob, {"type": "ready"})
            game_id = manager.player_matches[("duel", "alice")]
            task = manager.matches[game_id]["duel_task"]
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            manager.matches[game_id]["signal"] = True
            await manager.handle("duel", "bob", bob, {"type": "react"})
        self.assertEqual([event for event in bob.events if event["type"] == "result"][-1]["result"], "win")
        self.assertEqual([event for event in alice.events if event["type"] == "result"][-1]["result"], "lose")


class UpgradeDec2026Tests(unittest.IsolatedAsyncioTestCase):
    """Tests for the Dec 2026 upgrade: refresh tokens + login rate limiting."""

    def setUp(self):
        main.login_failure_events.clear()

    def test_refresh_token_round_trip(self):
        token = main.create_refresh_token("alice")
        self.assertEqual(main.decode_refresh_token(token), "alice")

    def test_refresh_token_cannot_be_used_as_access_token(self):
        token = main.create_refresh_token("alice")
        with self.assertRaises(HTTPException) as error:
            main.decode_access_token(token)
        self.assertEqual(error.exception.status_code, 401)

    def test_access_token_cannot_be_used_as_refresh_token(self):
        token = main.create_access_token("alice")
        with self.assertRaises(HTTPException) as error:
            main.decode_refresh_token(token)
        self.assertEqual(error.exception.status_code, 401)

    def test_legacy_token_without_typ_is_accepted_as_access(self):
        # Token tạo trước nâng cấp không có claim "typ" vẫn đăng nhập được.
        import base64 as _b64
        import hashlib as _hl
        import hmac as _hm
        import json as _js
        import time as _t

        payload = _b64.urlsafe_b64encode(_js.dumps(
            {"sub": "alice", "iat": int(_t.time()), "exp": int(_t.time()) + 3600},
            separators=(",", ":"),
        ).encode()).rstrip(b"=").decode()
        signature = _b64.urlsafe_b64encode(
            _hm.new(main.AUTH_SECRET.encode(), payload.encode(), _hl.sha256).digest()
        ).rstrip(b"=").decode()
        self.assertEqual(main.decode_access_token(f"{payload}.{signature}"), "alice")

    async def test_login_rate_limit_after_repeated_failures(self):
        for _ in range(main.LOGIN_RATE_LIMIT):
            await main.record_login_failure("alice")
        self.assertTrue(await main.login_is_rate_limited("alice"))
        await main.clear_login_failures("alice")
        self.assertFalse(await main.login_is_rate_limited("alice"))

    async def test_login_rate_limit_is_per_user(self):
        for _ in range(main.LOGIN_RATE_LIMIT):
            await main.record_login_failure("alice")
        self.assertFalse(await main.login_is_rate_limited("bob"))


class GoldBotSignalTests(unittest.IsolatedAsyncioTestCase):
    """MVP tích hợp: POST /api/bot/gold-signal (header X-Bot-Secret)."""

    def _payload(self, **overrides):
        payload = {
            "type": "alert",
            "title": "Cảnh báo giá SJC",
            "body": "SJC bán ra vượt 136.000.000 ₫/lượng.",
            "room": "gold-signals",
            "source": "gold-app",
        }
        payload.update(overrides)
        return main.GoldSignalSchema(**payload)

    def _request(self, secret=None):
        headers = [] if secret is None else [(b"x-bot-secret", secret.encode())]
        return Request({
            "type": "http",
            "method": "POST",
            "path": "/api/bot/gold-signal",
            "headers": headers,
        })

    def test_signal_schema_rejects_unknown_type(self):
        with self.assertRaises(ValidationError):
            self._payload(type="news")

    def test_signal_schema_defaults_room_and_source(self):
        payload = main.GoldSignalSchema(type="price", title="Giá SJC", body="Mua 132 · Bán 136")
        self.assertEqual(payload.room, "gold-signals")
        self.assertEqual(payload.source, "gold-app")

    async def test_gold_room_is_public_for_any_registered_user(self):
        self.assertTrue(await main.is_room_member(main.GOLD_SIGNALS_ROOM, "alice"))

    async def test_signal_rejected_when_bot_secret_not_configured(self):
        with patch.object(main, "BOT_SECRET", ""):
            with self.assertRaises(HTTPException) as error:
                await main.receive_gold_signal(self._payload(), self._request("anything"))
        self.assertEqual(error.exception.status_code, 503)

    async def test_signal_rejected_with_wrong_or_missing_secret(self):
        inserted = []

        class Messages:
            async def insert_one(self, doc):
                inserted.append(doc)

        with (
            patch.object(main, "BOT_SECRET", "s3cret"),
            patch.object(main, "message_collection", Messages()),
        ):
            for request in (self._request("wrong"), self._request(None)):
                with self.assertRaises(HTTPException) as error:
                    await main.receive_gold_signal(self._payload(), request)
                self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(inserted, [])

    async def test_signal_rejected_for_other_room(self):
        with patch.object(main, "BOT_SECRET", "s3cret"):
            with self.assertRaises(HTTPException) as error:
                await main.receive_gold_signal(
                    self._payload(room="group_abc"), self._request("s3cret")
                )
        self.assertEqual(error.exception.status_code, 400)

    async def test_signal_with_correct_secret_creates_bot_message_and_broadcasts(self):
        inserted = {}
        broadcasts = []

        class Messages:
            async def insert_one(self, doc):
                result = AsyncMock()
                result.inserted_id = main.ObjectId()
                inserted.update(doc)
                inserted["_inserted_id"] = result.inserted_id
                return result

        class Manager:
            async def broadcast_to_room(self, room, data):
                broadcasts.append((room, data))

        with (
            patch.object(main, "BOT_SECRET", "s3cret"),
            patch.object(main, "message_collection", Messages()),
            patch.object(main, "manager", Manager()),
            patch.object(main, "ensure_gold_bot_account", AsyncMock()),
        ):
            result = await main.receive_gold_signal(self._payload(), self._request("s3cret"))

        self.assertTrue(result["ok"])
        self.assertEqual(result["message_id"], str(inserted["_inserted_id"]))
        self.assertEqual(inserted["sender"], main.GOLD_BOT_USERNAME)
        self.assertEqual(inserted["room"], main.GOLD_SIGNALS_ROOM)
        self.assertEqual(inserted["signal_type"], "alert")
        self.assertEqual(inserted["title"], "Cảnh báo giá SJC")
        self.assertTrue(inserted["is_bot"])
        self.assertEqual(len(broadcasts), 1)
        room, data = broadcasts[0]
        self.assertEqual(room, main.GOLD_SIGNALS_ROOM)
        self.assertEqual(data["_id"], result["message_id"])
        self.assertEqual(data["sender"], main.GOLD_BOT_USERNAME)

    async def test_ensure_gold_bot_account_creates_user_and_room_once(self):
        class Users:
            def __init__(self):
                self.inserted = None

            async def find_one(self, query, projection):
                return None

            async def insert_one(self, doc):
                self.inserted = doc

        class Groups:
            def __init__(self):
                self.call = None

            async def update_one(self, query, update, upsert):
                self.call = (query, update, upsert)

        class FakeDatabase:
            def __init__(self, groups):
                self._groups = groups

            def __getitem__(self, name):
                self.requested = name
                return self._groups

        users = Users()
        groups = Groups()
        fake_db = FakeDatabase(groups)
        with (
            patch.object(main, "user_collection", users),
            patch.object(main, "database", fake_db),
        ):
            await main.ensure_gold_bot_account()
        self.assertIsNotNone(users.inserted)
        self.assertEqual(users.inserted["username"], main.GOLD_BOT_USERNAME)
        self.assertTrue(users.inserted["is_bot"])
        self.assertEqual(users.inserted["display_name"], main.GOLD_BOT_DISPLAY_NAME)
        self.assertEqual(fake_db.requested, "groups")
        query, update, upsert = groups.call
        self.assertEqual(query, {"_id": main.GOLD_SIGNALS_ROOM})
        self.assertEqual(update["$setOnInsert"]["name"], "Tín hiệu giá vàng")
        self.assertTrue(upsert)


class PollForwardMentionTests(unittest.IsolatedAsyncioTestCase):
    """Bình chọn, chuyển tiếp tin nhắn và nhắc tên (@mention) — nâng cấp 11/12/2026."""

    class FakeMessages:
        def __init__(self):
            self.docs = {}

        async def insert_one(self, message):
            message_id = main.ObjectId()
            stored = dict(message)
            stored["_id"] = message_id
            self.docs[str(message_id)] = stored
            return type("InsertResult", (), {"inserted_id": message_id})()

        def _matches(self, doc, query):
            for key, expected in query.items():
                actual = doc.get(key)
                if isinstance(expected, dict) and "$ne" in expected:
                    if actual == expected["$ne"]:
                        return False
                elif str(actual) != str(expected):
                    return False
            return True

        async def find_one(self, query, projection=None):
            for doc in self.docs.values():
                if self._matches(doc, query):
                    return doc
            return None

        async def update_one(self, query, update):
            for doc in self.docs.values():
                if self._matches(doc, query):
                    for path, value in update.get("$set", {}).items():
                        target = doc
                        parts = path.split(".")
                        for part in parts[:-1]:
                            target = target.setdefault(part, {})
                        target[parts[-1]] = value
                    return type("UpdateResult", (), {"matched_count": 1})()
            return type("UpdateResult", (), {"matched_count": 0})()

    def setUp(self):
        self.messages = self.FakeMessages()
        self.manager = type("Manager", (), {"broadcast_to_room": AsyncMock()})()
        self.patches = [
            patch.object(main, "message_collection", self.messages),
            patch.object(main, "manager", self.manager),
            patch.object(main, "is_room_member", AsyncMock(return_value=True)),
            patch.object(main, "allow_chat_message", AsyncMock(return_value=True)),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in self.patches])

    def test_poll_schema_normalizes_and_rejects_duplicates(self):
        poll = main.PollCreateSchema(question="  Vàng tăng hay giảm? ", options=[" Tăng ", "Giảm"])
        self.assertEqual(poll.question, "Vàng tăng hay giảm?")
        self.assertEqual(poll.options, ["Tăng", "Giảm"])
        with self.assertRaises(ValidationError):
            main.PollCreateSchema(question="?", options=["Tăng", "tăng"])
        with self.assertRaises(ValidationError):
            main.PollCreateSchema(question="?", options=["Chỉ một"])

    def test_extract_mentions_dedupes_and_ignores_emails(self):
        self.assertEqual(
            main.extract_mentions("Chào @alice và @bob.smith, @alice xem giá chưa? mail a@alice.com"),
            ["alice", "bob.smith"],
        )
        self.assertEqual(main.extract_mentions("không nhắc ai"), [])

    async def test_create_vote_change_and_close_poll(self):
        created = await main.create_poll(
            "group_1",
            main.PollCreateSchema(question="Phiên tới vàng?", options=["Tăng", "Giảm"]),
            "alice",
        )
        self.assertEqual(created["poll"]["total_votes"], 0)
        self.assertEqual(len(created["poll"]["options"]), 2)
        self.manager.broadcast_to_room.assert_awaited()

        voted = await main.vote_poll(
            "group_1", created["_id"], main.PollVoteSchema(option_id="opt1"), "bob",
        )
        self.assertEqual(voted["poll"]["total_votes"], 1)
        self.assertEqual(voted["poll"]["options"][0]["voters"], ["bob"])

        changed = await main.vote_poll(
            "group_1", created["_id"], main.PollVoteSchema(option_id="opt2"), "bob",
        )
        self.assertEqual(changed["poll"]["total_votes"], 1)
        self.assertEqual(changed["poll"]["options"][1]["votes"], 1)

        with self.assertRaises(HTTPException) as error:
            await main.close_poll("group_1", created["_id"], "bob")
        self.assertEqual(error.exception.status_code, 403)

        closed = await main.close_poll("group_1", created["_id"], "alice")
        self.assertTrue(closed["poll"]["closed"])
        with self.assertRaises(HTTPException) as error:
            await main.vote_poll(
                "group_1", created["_id"], main.PollVoteSchema(option_id="opt1"), "carol",
            )
        self.assertEqual(error.exception.status_code, 409)

    async def test_vote_rejects_unknown_option(self):
        created = await main.create_poll(
            "group_1",
            main.PollCreateSchema(question="?", options=["A", "B"]),
            "alice",
        )
        with self.assertRaises(HTTPException) as error:
            await main.vote_poll(
                "group_1", created["_id"], main.PollVoteSchema(option_id="opt9"), "bob",
            )
        self.assertEqual(error.exception.status_code, 400)

    async def test_forward_message_copies_with_origin(self):
        source_id = main.ObjectId()
        self.messages.docs[str(source_id)] = {
            "_id": source_id, "room": "group_1", "sender": "bob",
            "content": "Giá SJC vừa tăng @alice", "is_deleted": False,
        }
        forwarded = await main.forward_message(
            "group_1",
            main.ForwardMessageSchema(message_id=str(source_id), target_room="gold-signals"),
            "alice",
        )
        self.assertEqual(forwarded["room"], "gold-signals")
        self.assertEqual(forwarded["sender"], "alice")
        self.assertEqual(forwarded["forwarded_from"]["sender"], "bob")
        self.assertEqual(forwarded["mentions"], ["alice"])
        self.manager.broadcast_to_room.assert_awaited()

    async def test_forward_rejects_same_room_and_polls(self):
        with self.assertRaises(HTTPException) as error:
            await main.forward_message(
                "group_1",
                main.ForwardMessageSchema(message_id=str(main.ObjectId()), target_room="group_1"),
                "alice",
            )
        self.assertEqual(error.exception.status_code, 400)

        poll_id = main.ObjectId()
        self.messages.docs[str(poll_id)] = {
            "_id": poll_id, "room": "group_1", "sender": "bob",
            "content": "📊 Bình chọn", "is_deleted": False,
            "poll": {"question": "?", "options": [], "votes": {}, "closed": False},
        }
        with self.assertRaises(HTTPException) as error:
            await main.forward_message(
                "group_1",
                main.ForwardMessageSchema(message_id=str(poll_id), target_room="group_2"),
                "alice",
            )
        self.assertEqual(error.exception.status_code, 400)

    async def test_poll_requires_room_membership(self):
        with patch.object(main, "is_room_member", AsyncMock(return_value=False)):
            with self.assertRaises(HTTPException) as error:
                await main.create_poll(
                    "group_1",
                    main.PollCreateSchema(question="?", options=["A", "B"]),
                    "eve",
                )
        self.assertEqual(error.exception.status_code, 403)


class GoldTickerTests(unittest.IsolatedAsyncioTestCase):
    """GET /api/gold/ticker: thanh giá vàng trên cùng màn hình chat."""

    def setUp(self):
        main._gold_ticker_cache.update({"fetched_at": 0.0, "payload": None})

    def tearDown(self):
        main._gold_ticker_cache.update({"fetched_at": 0.0, "payload": None})

    async def test_ticker_returns_fetched_price(self):
        payload = {
            "available": True,
            "price": 4330.5,
            "change": 30.5,
            "change_pct": 0.7093,
            "quote_time": "2026-12-11T10:00:00+07:00",
            "source": main.GOLD_TICKER_SOURCE,
        }
        with patch.object(main, "fetch_gold_ticker", return_value=payload) as fetch:
            result = await main.get_gold_ticker("alice")
        fetch.assert_called_once_with()
        self.assertEqual(result, payload)

    async def test_ticker_fetch_failure_returns_unavailable_not_error(self):
        with patch.object(main, "fetch_gold_ticker", side_effect=OSError("network down")):
            result = await main.get_gold_ticker("alice")
        self.assertEqual(result, {"available": False, "source": main.GOLD_TICKER_SOURCE})

    async def test_ticker_caches_within_ttl(self):
        payload = {"available": True, "price": 4330.5}
        with patch.object(main, "fetch_gold_ticker", return_value=payload) as fetch:
            first = await main.get_gold_ticker("alice")
            second = await main.get_gold_ticker("bob")
        fetch.assert_called_once_with()
        self.assertEqual(first, payload)
        self.assertEqual(second, payload)

    def test_fetch_gold_ticker_parses_yahoo_meta(self):
        body = json.dumps({
            "chart": {"result": [{"meta": {
                "regularMarketPrice": 4330.5,
                "chartPreviousClose": 4300.0,
                "regularMarketTime": 1796958000,
            }}]},
        }).encode("utf-8")

        class Response:
            def __enter__(self):
                return io.BytesIO(body)

            def __exit__(self, *args):
                return False

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["user_agent"] = request.get_header("User-agent")
            captured["timeout"] = timeout
            return Response()

        with patch.object(main.urllib.request, "urlopen", fake_urlopen):
            result = main.fetch_gold_ticker()

        self.assertIn("query1.finance.yahoo.com/v8/finance/chart/GC=F", captured["url"])
        self.assertIn("range=1d", captured["url"])
        self.assertIn("interval=1m", captured["url"])
        self.assertIn("Mozilla/5.0", captured["user_agent"])
        self.assertEqual(captured["timeout"], 5)
        self.assertEqual(result, {
            "available": True,
            "price": 4330.5,
            "change": 30.5,
            "change_pct": 0.7093,
            "quote_time": "2026-12-11T10:00:00+07:00",
            "source": main.GOLD_TICKER_SOURCE,
        })

    def test_fetch_gold_ticker_rejects_malformed_payload(self):
        class Response:
            def __enter__(self):
                return io.BytesIO(b'{"chart": {"result": []}}')

            def __exit__(self, *args):
                return False

        with patch.object(main.urllib.request, "urlopen", return_value=Response()):
            with self.assertRaises(ValueError):
                main.fetch_gold_ticker()


class _FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, spec, direction=None):
        if direction is not None:
            keys = [(spec, direction)]
        else:
            keys = spec if isinstance(spec, list) else [(spec, 1)]
        for key, direction in reversed(keys):
            self._docs.sort(key=lambda doc: doc.get(key), reverse=direction < 0)
        return self

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    async def to_list(self, length):
        return self._docs[:length]


class _FakeCollection:
    """MongoDB giả tối giản: đủ insert/find/update/delete cho bot tự động."""

    def __init__(self):
        self.docs = {}

    @staticmethod
    def _matches(doc, query):
        for key, expected in query.items():
            actual = doc.get(key)
            if isinstance(expected, dict):
                for operator, value in expected.items():
                    if operator == "$ne" and actual == value:
                        return False
                    if operator == "$lt" and not (actual is not None and actual < value):
                        return False
            elif actual != expected:
                return False
        return True

    async def insert_one(self, doc):
        import copy

        stored = copy.deepcopy(doc)
        stored.setdefault("_id", main.ObjectId())
        if stored["_id"] in self.docs:
            raise main.DuplicateKeyError("duplicate")
        self.docs[stored["_id"]] = stored
        result = AsyncMock()
        result.inserted_id = stored["_id"]
        return result

    async def find_one(self, query, projection=None):
        import copy

        for doc in self.docs.values():
            if self._matches(doc, query):
                return copy.deepcopy(doc)
        return None

    def find(self, query=None, projection=None):
        import copy

        return _FakeCursor([
            copy.deepcopy(doc) for doc in self.docs.values()
            if self._matches(doc, query or {})
        ])

    async def update_one(self, query, update, upsert=False):
        result = AsyncMock()
        result.matched_count = 0
        result.modified_count = 0
        result.upserted_id = None
        target = None
        for doc in self.docs.values():
            if self._matches(doc, query):
                target = doc
                break
        if target is None:
            if not upsert:
                return result
            target = {
                key: value for key, value in query.items()
                if not isinstance(value, dict)
            }
            target.setdefault("_id", main.ObjectId())
            self.docs[target["_id"]] = target
            result.upserted_id = target["_id"]
        else:
            result.matched_count = 1
        for key, value in (update.get("$set") or {}).items():
            parts = key.split(".")
            node = target
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        for key, value in (update.get("$inc") or {}).items():
            target[key] = target.get(key, 0) + value
        result.modified_count = 1
        return result

    async def delete_one(self, query):
        for doc_id, doc in list(self.docs.items()):
            if self._matches(doc, query):
                del self.docs[doc_id]
                break


class GoldBotAutomationTests(unittest.IsolatedAsyncioTestCase):
    """Bot tự sống: cảnh báo ngưỡng, bản tin sáng, chốt sổ dự đoán, leaderboard."""

    def setUp(self):
        self.messages = _FakeCollection()
        self.state = _FakeCollection()
        self.scores = _FakeCollection()
        self.room_broadcasts = []
        self.all_broadcasts = []
        outer = self

        class Manager:
            async def broadcast_to_room(self, room, data):
                outer.room_broadcasts.append((room, data))

            async def broadcast_to_all(self, data):
                outer.all_broadcasts.append(data)

        self._patches = [
            patch.object(main, "message_collection", self.messages),
            patch.object(main, "gold_bot_state_collection", self.state),
            patch.object(main, "gold_prediction_score_collection", self.scores),
            patch.object(main, "manager", Manager()),
            patch.object(main, "ensure_gold_bot_account", AsyncMock()),
        ]
        for item in self._patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in self._patches])

    def _ticker(self, change_pct):
        price = 3700.0
        return {
            "available": True,
            "price": price,
            "change": round(price * change_pct / 100, 2),
            "change_pct": change_pct,
            "quote_time": "2026-12-11T09:55:00+07:00",
            "source": main.GOLD_TICKER_SOURCE,
        }

    def _now(self, day=11, hour=10, minute=0):
        return main.DateTime(2026, 12, day, hour, minute, tzinfo=main.VN_TIMEZONE)

    def _bot_messages(self):
        return [doc for doc in self.messages.docs.values() if doc.get("sender") == "goldbot"]

    def test_threshold_and_direction_rules(self):
        self.assertEqual(main.gold_alert_level(0.99), 0)
        self.assertEqual(main.gold_alert_level(1.0), 1)
        self.assertEqual(main.gold_alert_level(-2.7), 2)
        self.assertEqual(main.gold_direction_from_change_pct(0.11), "up")
        self.assertEqual(main.gold_direction_from_change_pct(0.1), "flat")
        self.assertEqual(main.gold_direction_from_change_pct(-0.1), "flat")
        self.assertEqual(main.gold_direction_from_change_pct(-0.5), "down")

    async def test_price_alert_posts_once_per_threshold_per_day(self):
        self.assertTrue(await main.check_gold_price_alert(self._ticker(1.2), self._now()))
        self.assertFalse(await main.check_gold_price_alert(self._ticker(1.5), self._now()))
        self.assertTrue(await main.check_gold_price_alert(self._ticker(2.1), self._now()))
        # Chiều ngược lại là ngưỡng riêng.
        self.assertTrue(await main.check_gold_price_alert(self._ticker(-1.3), self._now()))
        # Ngày mới được báo lại.
        self.assertTrue(await main.check_gold_price_alert(self._ticker(1.2), self._now(day=12)))
        alerts = [m for m in self._bot_messages() if m["signal_type"] == "alert"]
        self.assertEqual(len(alerts), 4)
        self.assertIn("tăng 1%", alerts[0]["title"])
        self.assertIn("không phải lời khuyên đầu tư", alerts[0]["content"])
        # Toast: mỗi tin bot đều phát sự kiện gold_signal_alert toàn cục.
        self.assertEqual(len(self.all_broadcasts), 4)
        self.assertTrue(all(e["type"] == "gold_signal_alert" for e in self.all_broadcasts))

    async def test_price_alert_jump_over_thresholds_posts_single_message(self):
        self.assertTrue(await main.check_gold_price_alert(self._ticker(2.3), self._now()))
        self.assertFalse(await main.check_gold_price_alert(self._ticker(1.4), self._now()))
        self.assertEqual(len(self._bot_messages()), 1)
        self.assertIn("tăng 2%", self._bot_messages()[0]["title"])

    async def test_morning_brief_and_daily_poll_once_per_day(self):
        # Trước 8h chưa đăng.
        self.assertFalse(await main.maybe_post_morning_brief(self._ticker(0.5), self._now(hour=7)))
        # Sau 8h đăng bù một lần: bản tin + bình chọn của bot.
        self.assertTrue(await main.maybe_post_morning_brief(self._ticker(0.5), self._now(hour=9)))
        self.assertFalse(await main.maybe_post_morning_brief(self._ticker(0.6), self._now(hour=10)))
        messages = self._bot_messages()
        self.assertEqual(len(messages), 2)
        poll_message = next(m for m in messages if m.get("poll"))
        self.assertEqual(poll_message["poll"]["created_by"], "goldbot")
        self.assertEqual(
            [o["text"] for o in poll_message["poll"]["options"]],
            ["Tăng", "Giảm", "Đi ngang"],
        )
        state = self.state.docs["daily_poll:2026-12-11"]
        self.assertEqual(state["message_id"], str(poll_message["_id"]))
        self.assertFalse(state["settled"])

    async def test_morning_brief_without_catchup_only_in_window(self):
        with patch.object(main, "GOLD_BOT_MORNING_CATCHUP", False):
            self.assertFalse(
                await main.maybe_post_morning_brief(self._ticker(0.5), self._now(hour=9))
            )
            self.assertTrue(
                await main.maybe_post_morning_brief(
                    self._ticker(0.5), self._now(hour=8, minute=5)
                )
            )

    async def test_settlement_awards_points_and_closes_poll(self):
        await main.maybe_post_morning_brief(self._ticker(0.5), self._now(hour=9))
        poll_message = next(m for m in self._bot_messages() if m.get("poll"))
        stored = self.messages.docs[poll_message["_id"]]
        import hashlib

        for username, option_id in (("alice", "opt1"), ("bob", "opt2"), ("carol", "opt1")):
            key = hashlib.sha256(username.encode()).hexdigest()
            stored["poll"]["votes"][key] = {"username": username, "option_id": option_id}
        # Sáng hôm sau giá tăng 0,5% → Tăng đúng, alice + carol được 10 điểm.
        settled = await main.settle_pending_daily_gold_polls(
            self._ticker(0.5), self._now(day=12, hour=8)
        )
        self.assertEqual(settled, 1)
        self.assertEqual(self.scores.docs["alice"]["points"], 10)
        self.assertEqual(self.scores.docs["alice"]["correct"], 1)
        self.assertEqual(self.scores.docs["bob"]["points"], 0)
        self.assertEqual(self.scores.docs["bob"]["total"], 1)
        self.assertTrue(stored["poll"]["closed"])
        summary = self._bot_messages()[-1]
        self.assertIn("Kết quả dự đoán", summary["title"])
        self.assertIn("2/3 người đoán đúng", summary["content"])
        # Chốt lại lần nữa không cộng điểm trùng.
        settled = await main.settle_pending_daily_gold_polls(
            self._ticker(0.5), self._now(day=13, hour=8)
        )
        self.assertEqual(settled, 0)
        self.assertEqual(self.scores.docs["alice"]["points"], 10)

    async def test_leaderboard_api_orders_by_points(self):
        for username, points, correct, total in (
            ("bob", 20, 2, 4), ("alice", 30, 3, 4), ("carol", 20, 1, 2),
        ):
            await self.scores.insert_one({
                "_id": username, "username": username,
                "points": points, "correct": correct, "total": total,
            })
        result = await main.gold_leaderboard("alice")
        rows = result["leaderboard"]
        self.assertEqual([row["username"] for row in rows], ["alice", "bob", "carol"])
        self.assertEqual(rows[0]["rank"], 1)
        self.assertEqual(rows[0]["accuracy_pct"], 75.0)
        self.assertEqual(result["rules"]["points_per_correct"], 10)

    async def test_run_checks_skips_when_price_unavailable(self):
        with patch.object(
            main, "get_gold_ticker_payload",
            AsyncMock(return_value={"available": False, "source": main.GOLD_TICKER_SOURCE}),
        ):
            await main.run_gold_bot_checks(self._now(hour=9))
        self.assertEqual(self._bot_messages(), [])


class PublicConfigTests(unittest.IsolatedAsyncioTestCase):
    """GET /api/config: cấp GOLD_DASHBOARD_URL cho frontend, không lộ secret."""

    async def test_config_empty_when_env_unset(self):
        with patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("GOLD_DASHBOARD_URL", None)
            self.assertEqual(await main.public_config(), {"gold_dashboard_url": ""})

    async def test_config_returns_dashboard_url_from_env(self):
        with patch.dict(
            "os.environ",
            {"GOLD_DASHBOARD_URL": " https://gold.example.com "},
        ):
            self.assertEqual(
                await main.public_config(),
                {"gold_dashboard_url": "https://gold.example.com"},
            )


class FakeStoryCursor:
    def __init__(self, documents):
        self.documents = documents

    def sort(self, key, direction):
        self.documents.sort(key=lambda doc: doc.get(key), reverse=direction < 0)
        return self

    def limit(self, count):
        self.documents = self.documents[:count]
        return self

    async def to_list(self, length):
        return self.documents[:length]


def _story_query_matches(document, query):
    for key, condition in query.items():
        if key == "$or":
            if not any(_story_query_matches(document, option) for option in condition):
                return False
            continue
        value = document.get(key)
        if isinstance(condition, dict):
            for operator, operand in condition.items():
                if operator == "$gt" and not (value is not None and value > operand):
                    return False
                if operator == "$gte" and not (value is not None and value >= operand):
                    return False
                if operator == "$lt" and not (value is not None and value < operand):
                    return False
                if operator == "$lte" and not (value is not None and value <= operand):
                    return False
                if operator == "$in" and value not in operand:
                    return False
                if operator == "$nin" and value in operand:
                    return False
                if operator == "$exists" and (key in document) != bool(operand):
                    return False
                if operator == "$ne":
                    # Mongo: khớp khi giá trị khác operand; với mảng là
                    # "không chứa operand" (dùng cho toggle thích).
                    if isinstance(value, list):
                        if operand in value:
                            return False
                    elif value == operand:
                        return False
        elif value != condition:
            return False
    return True


class FakeStoryCollection:
    """Collection giả lập tối thiểu cho story (không cần Mongo thật)."""

    def __init__(self, documents=None):
        self.documents = list(documents or [])

    async def insert_one(self, document):
        from bson import ObjectId

        document = dict(document)
        document["_id"] = ObjectId()
        self.documents.append(document)

        class Result:
            inserted_id = document["_id"]

        return Result()

    async def find_one(self, query, projection=None):
        for document in self.documents:
            if _story_query_matches(document, query):
                item = dict(document)
                if projection:
                    if any(v == 1 for k, v in projection.items() if k != "_id"):
                        item = {k: item[k] for k, v in projection.items()
                                if v == 1 and k in item}
                    else:
                        for key, value in projection.items():
                            if value == 0:
                                item.pop(key, None)
                return item
        return None

    def find(self, query, projection=None):
        matched = []
        for document in self.documents:
            if not _story_query_matches(document, query):
                continue
            item = dict(document)
            if projection:
                if any(value == 1 for key, value in projection.items() if key != "_id"):
                    item = {
                        key: item[key]
                        for key, value in projection.items()
                        if value == 1 and key in item
                    }
                else:
                    for key, value in projection.items():
                        if value == 0:
                            item.pop(key, None)
            matched.append(item)
        return FakeStoryCursor(matched)

    async def count_documents(self, query):
        return sum(1 for doc in self.documents if _story_query_matches(doc, query))

    async def update_one(self, query, update, upsert=False):
        class Result:
            modified_count = 0

        for document in self.documents:
            if _story_query_matches(document, query):
                for key, value in update.get("$addToSet", {}).items():
                    values = document.setdefault(key, [])
                    if value not in values:
                        values.append(value)
                for key, value in update.get("$pull", {}).items():
                    values = document.get(key, [])
                    document[key] = [item for item in values if item != value]
                for key, value in update.get("$inc", {}).items():
                    document[key] = (document.get(key) or 0) + value
                for key, value in update.get("$set", {}).items():
                    document[key] = value
                Result.modified_count = 1
                return Result()
        if upsert:
            document = {
                key: value for key, value in query.items()
                if not isinstance(value, dict)
            }
            document.update(update.get("$set", {}))
            self.documents.append(document)
            Result.modified_count = 1
        return Result()

    async def delete_one(self, query):
        self.documents = [
            doc for doc in self.documents if not _story_query_matches(doc, query)
        ]

    async def delete_many(self, query):
        self.documents = [
            doc for doc in self.documents if not _story_query_matches(doc, query)
        ]


class FakeUpload:
    def __init__(self, data, content_type="image/jpeg"):
        self._buffer = io.BytesIO(data)
        self.content_type = content_type
        self.filename = "story.jpg"

    async def read(self, size=-1):
        return self._buffer.read(size)

    async def close(self):
        self._buffer.close()


JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def _story_document(username, *, hours_ago=1, viewers=None, caption=""):
    import datetime

    created = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours_ago)
    from bson import ObjectId

    return {
        "_id": ObjectId(),
        "username": username,
        "caption": caption,
        "image": JPEG_BYTES,
        "content_type": "image/jpeg",
        "created_at": created,
        "expires_at": created + datetime.timedelta(hours=24),
        "viewers": list(viewers or []),
    }


class StoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stories = FakeStoryCollection()
        self.users = FakeStoryCollection([
            {"username": "alice", "avatar_url": ""},
            {"username": "bob", "avatar_url": ""},
        ])
        self.broadcast = AsyncMock()
        self.patches = [
            patch.object(main, "story_collection", self.stories),
            patch.object(main, "user_collection", self.users),
            patch.object(main.manager, "broadcast_to_inboxes", self.broadcast),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    async def test_create_story_stores_image_and_broadcasts(self):
        result = await main.create_story(FakeUpload(JPEG_BYTES), "alice", "  Giá vàng hôm nay  ")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["story"]["caption"], "Giá vàng hôm nay")
        self.assertTrue(result["story"]["is_mine"])
        self.assertEqual(result["story"]["view_count"], 0)
        self.assertEqual(len(self.stories.documents), 1)
        stored = self.stories.documents[0]
        self.assertEqual(stored["image"], JPEG_BYTES)
        lifetime = stored["expires_at"] - stored["created_at"]
        self.assertEqual(lifetime.total_seconds(), 24 * 60 * 60)
        self.broadcast.assert_awaited_once()
        event = self.broadcast.await_args.args[0]
        self.assertEqual(event["type"], "story_new")
        self.assertEqual(self.broadcast.await_args.kwargs["exclude_username"], "alice")

    async def test_create_story_rejects_non_image_and_oversized(self):
        with self.assertRaises(HTTPException) as error:
            await main.create_story(FakeUpload(b"not an image at all"), "alice", "")
        self.assertEqual(error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as error:
            await main.create_story(
                FakeUpload(JPEG_BYTES, content_type="application/pdf"), "alice", ""
            )
        self.assertEqual(error.exception.status_code, 400)
        oversized = b"\xff\xd8\xff" + b"\x00" * (main.MAX_STORY_IMAGE_BYTES + 1)
        with self.assertRaises(HTTPException) as error:
            await main.create_story(FakeUpload(oversized), "alice", "")
        self.assertEqual(error.exception.status_code, 413)
        self.assertEqual(self.stories.documents, [])

    async def test_create_story_enforces_active_limit(self):
        self.stories.documents = [
            _story_document("alice", hours_ago=1)
            for _ in range(main.MAX_ACTIVE_STORIES_PER_USER)
        ]
        with self.assertRaises(HTTPException) as error:
            await main.create_story(FakeUpload(JPEG_BYTES), "alice", "")
        self.assertEqual(error.exception.status_code, 429)

    async def test_list_groups_own_first_and_filters_expired(self):
        expired = _story_document("bob", hours_ago=25)
        bob_story = _story_document("bob", hours_ago=2)
        alice_story = _story_document("alice", hours_ago=3, viewers=["bob"])
        self.stories.documents = [expired, bob_story, alice_story]
        result = await main.list_stories("alice")
        usernames = [group["username"] for group in result["groups"]]
        self.assertEqual(usernames, ["alice", "bob"])
        own, other = result["groups"]
        self.assertTrue(own["is_me"])
        self.assertEqual(own["stories"][0]["view_count"], 1)
        self.assertTrue(other["has_unseen"])
        self.assertIsNone(other["stories"][0]["view_count"])
        self.assertFalse(other["stories"][0]["seen"])
        # Story hết hạn bị dọn khỏi collection.
        self.assertNotIn(expired["_id"], [doc["_id"] for doc in self.stories.documents])

    async def test_view_marks_seen_once_and_owner_sees_count(self):
        story = _story_document("alice")
        self.stories.documents = [story]
        await main.mark_story_viewed(str(story["_id"]), "bob")
        await main.mark_story_viewed(str(story["_id"]), "bob")
        self.assertEqual(self.stories.documents[0]["viewers"], ["bob"])
        own_view = await main.mark_story_viewed(str(story["_id"]), "alice")
        self.assertEqual(own_view["view_count"], 1)
        detail = await main.get_story(str(story["_id"]), "alice")
        self.assertEqual(detail["story"]["viewers"], ["bob"])
        other_detail = await main.get_story(str(story["_id"]), "bob")
        self.assertNotIn("viewers", other_detail["story"])
        self.assertTrue(other_detail["story"]["seen"])

    async def test_delete_only_own_story(self):
        story = _story_document("alice")
        self.stories.documents = [story]
        with self.assertRaises(HTTPException) as error:
            await main.delete_story(str(story["_id"]), "bob")
        self.assertEqual(error.exception.status_code, 403)
        result = await main.delete_story(str(story["_id"]), "alice")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.stories.documents, [])

    async def test_expired_or_unknown_story_is_404(self):
        expired = _story_document("alice", hours_ago=30)
        self.stories.documents = [expired]
        with self.assertRaises(HTTPException) as error:
            await main.get_story(str(expired["_id"]), "bob")
        self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(HTTPException) as error:
            await main.get_story_image("khong-phai-id", "bob")
        self.assertEqual(error.exception.status_code, 404)

    async def test_story_reaction_set_change_remove_owner_counts(self):
        story = _story_document("alice")
        self.stories.documents = [story]
        story_id = str(story["_id"])
        send = AsyncMock(return_value=True)
        with patch.object(main.manager, "send_to_user_anywhere", send):
            result = await main.react_to_story(
                story_id, main.ReactionSchema(reaction="haha"), "bob"
            )
            self.assertEqual(result["my_reaction"], "haha")
            self.assertEqual(result["reaction_count"], 1)
            result = await main.react_to_story(
                story_id, main.ReactionSchema(reaction="love"), "bob"
            )
            self.assertEqual(result["reaction_counts"], {"love": 1})
            # Chủ story thấy số lượng, người xem chỉ thấy của mình.
            own = await main.get_story(story_id, "alice")
            self.assertEqual(own["story"]["reaction_count"], 1)
            self.assertEqual(own["story"]["reactions_top"], ["love"])
            other = await main.get_story(story_id, "bob")
            self.assertEqual(other["story"]["my_reaction"], "love")
            self.assertIsNone(other["story"]["reaction_count"])
            # Bấm lại cùng loại thì bỏ; chủ story không tự thả được.
            result = await main.react_to_story(
                story_id, main.ReactionSchema(reaction="love"), "bob"
            )
            self.assertIsNone(result["my_reaction"])
            self.assertEqual(result["reaction_count"], 0)
            with self.assertRaises(HTTPException) as error:
                await main.react_to_story(
                    story_id, main.ReactionSchema(reaction="love"), "alice"
                )
            self.assertEqual(error.exception.status_code, 400)
        # Realtime chỉ gửi cho chủ story.
        self.assertTrue(send.await_count >= 1)
        self.assertEqual(send.await_args.args[0], "alice")
        self.assertEqual(send.await_args.args[1]["type"], "story_reaction")

    async def test_story_image_returns_bytes(self):
        story = _story_document("alice")
        self.stories.documents = [story]
        response = await main.get_story_image(str(story["_id"]), "bob")
        self.assertEqual(response.body, JPEG_BYTES)
        self.assertEqual(response.media_type, "image/jpeg")


class ProfilePageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import datetime

        self.users = FakeStoryCollection([
            {"username": "alice", "display_name": "Alice Vàng", "bio": "Mê vàng",
             "avatar_url": "", "phone": "+84912345678",
             "created_at": datetime.datetime.now(datetime.timezone.utc)},
            {"username": "bob", "avatar_url": ""},
        ])
        self.media = FakeStoryCollection()
        self.posts = FakeStoryCollection()
        self.stories = FakeStoryCollection()
        self.friend_requests = FakeStoryCollection([
            {"sender": "alice", "recipient": "bob", "status": "accepted"},
            {"sender": "alice", "recipient": "carol", "status": "pending"},
        ])
        self.patches = [
            patch.object(main, "user_collection", self.users),
            patch.object(main, "profile_media_collection", self.media),
            patch.object(main, "feed_post_collection", self.posts),
            patch.object(main, "story_collection", self.stories),
            patch.object(main, "friend_request_collection", self.friend_requests),
            patch.object(main, "follow_collection", FakeCollection2()),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    async def test_profile_page_stats_and_posts(self):
        self.posts.documents = [
            _feed_post_document("alice", caption="Bài một"),
            _feed_post_document("alice", caption="Bài hai"),
            _feed_post_document("bob", caption="Bài của Bob"),
        ]
        self.stories.documents = [_story_document("alice"), _story_document("bob")]
        page = await main.get_profile_page("alice", "bob")
        self.assertEqual(page["profile"]["display_name"], "Alice Vàng")
        self.assertFalse(page["profile"]["is_me"])
        self.assertNotIn("phone", page["profile"])
        self.assertEqual(page["stats"], {
            "post_count": 2, "story_count": 1, "friend_count": 1,
            "follower_count": 0, "following_count": 0,
        })
        self.assertEqual(page["relationship"]["friend_status"], "friends")
        self.assertEqual(len(page["stories"]), 1)
        posts = await main.list_profile_posts("alice", "bob", limit=10, cursor="")
        self.assertEqual(len(posts["posts"]), 2)
        self.assertTrue(all(post["username"] == "alice" for post in posts["posts"]))
        with self.assertRaises(HTTPException) as error:
            await main.get_profile_page("khong-co", "bob")
        self.assertEqual(error.exception.status_code, 404)

    async def test_upload_cover_and_avatar_stored_in_mongo(self):
        cover = await main.upload_my_cover(FakeUpload(JPEG_BYTES), "alice")
        self.assertTrue(cover["cover_url"].startswith("/api/profile/alice/cover?v="))
        avatar = await main.upload_my_avatar(FakeUpload(JPEG_BYTES), "alice")
        self.assertTrue(avatar["avatar_url"].startswith("/api/profile/alice/avatar?v="))
        alice = self.users.documents[0]
        self.assertEqual(alice["cover_url"], cover["cover_url"])
        self.assertEqual(alice["avatar_url"], avatar["avatar_url"])
        response = await main.get_profile_cover("alice", "bob")
        self.assertEqual(response.body, JPEG_BYTES)
        # Đổi ảnh bìa lần nữa ghi đè, không tạo bản ghi trùng.
        await main.upload_my_cover(FakeUpload(JPEG_BYTES), "alice")
        covers = [doc for doc in self.media.documents if doc["kind"] == "cover"]
        self.assertEqual(len(covers), 1)
        with self.assertRaises(HTTPException) as error:
            await main.upload_my_cover(FakeUpload(b"not an image"), "alice")
        self.assertEqual(error.exception.status_code, 400)
        oversized = b"\xff\xd8\xff" + b"\x00" * (main.MAX_PROFILE_IMAGE_BYTES + 1)
        with self.assertRaises(HTTPException) as error:
            await main.upload_my_avatar(FakeUpload(oversized), "alice")
        self.assertEqual(error.exception.status_code, 413)

    async def test_update_display_name_keeps_phone(self):
        await main.update_profile(
            "alice",
            main.UpdateProfileSchema(display_name="  Alice Mới  ", bio="Bio mới", avatar_url=""),
            "alice",
        )
        alice = self.users.documents[0]
        self.assertEqual(alice["display_name"], "Alice Mới")
        self.assertEqual(alice["bio"], "Bio mới")
        self.assertEqual(alice["phone"], "+84912345678")
        with self.assertRaises(HTTPException) as error:
            await main.update_profile(
                "alice", main.UpdateProfileSchema(display_name="Hack"), "bob"
            )
        self.assertEqual(error.exception.status_code, 403)


def _feed_post_document(username, *, caption="Bài đăng", likes=None, comment_count=0, image=None):
    import datetime

    from bson import ObjectId

    return {
        "_id": ObjectId(),
        "username": username,
        "caption": caption,
        "image": image,
        "content_type": "image/jpeg" if image else "",
        "created_at": datetime.datetime.now(datetime.timezone.utc),
        "likes": list(likes or []),
        "comment_count": comment_count,
    }


class FeedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = FakeStoryCollection()
        self.comments = FakeStoryCollection()
        self.users = FakeStoryCollection([
            {"username": "alice", "avatar_url": "https://example.com/alice.png"},
            {"username": "bob", "avatar_url": ""},
            {"username": "carol", "avatar_url": ""},
        ])
        self.broadcast = AsyncMock()
        self.patches = [
            patch.object(main, "feed_post_collection", self.posts),
            patch.object(main, "feed_comment_collection", self.comments),
            patch.object(main, "user_collection", self.users),
            patch.object(main, "friend_request_collection", FakeCollection2()),
            patch.object(main, "follow_collection", FakeCollection2()),
            patch.object(main, "schedule_push", _close_coro),
            patch.object(main.manager, "broadcast_to_inboxes", self.broadcast),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    async def test_create_text_post_and_broadcast(self):
        result = await main.create_feed_post("alice", "  Vàng hôm nay đẹp quá  ", None)
        post = result["post"]
        self.assertEqual(post["caption"], "Vàng hôm nay đẹp quá")
        self.assertFalse(post["has_image"])
        self.assertIsNone(post["image_url"])
        self.assertTrue(post["is_mine"])
        self.assertEqual(post["avatar_url"], "https://example.com/alice.png")
        self.assertEqual(post["like_count"], 0)
        self.assertEqual(len(self.posts.documents), 1)
        event = self.broadcast.await_args.args[0]
        self.assertEqual(event["type"], "feed_post_new")
        self.assertEqual(self.broadcast.await_args.kwargs["exclude_username"], "alice")

    async def test_create_image_post_stores_binary(self):
        result = await main.create_feed_post("bob", "", FakeUpload(JPEG_BYTES))
        post = result["post"]
        self.assertTrue(post["has_image"])
        self.assertEqual(post["image_url"], f"/api/feed/{post['id']}/image")
        self.assertEqual(self.posts.documents[0]["image"], JPEG_BYTES)
        response = await main.get_feed_post_image(post["id"], "alice")
        self.assertEqual(response.body, JPEG_BYTES)
        self.assertEqual(response.media_type, "image/jpeg")

    async def test_create_post_rejects_empty_bad_and_oversized_image(self):
        with self.assertRaises(HTTPException) as error:
            await main.create_feed_post("alice", "   ", None)
        self.assertEqual(error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as error:
            await main.create_feed_post("alice", "", FakeUpload(b"not an image at all"))
        self.assertEqual(error.exception.status_code, 400)
        oversized = b"\xff\xd8\xff" + b"\x00" * (main.MAX_FEED_IMAGE_BYTES + 1)
        with self.assertRaises(HTTPException) as error:
            await main.create_feed_post("alice", "", FakeUpload(oversized))
        self.assertEqual(error.exception.status_code, 413)
        self.assertEqual(self.posts.documents, [])

    async def test_create_post_daily_limit(self):
        self.posts.documents = [
            _feed_post_document("alice") for _ in range(main.MAX_FEED_POSTS_PER_DAY)
        ]
        with self.assertRaises(HTTPException) as error:
            await main.create_feed_post("alice", "Thêm một bài", None)
        self.assertEqual(error.exception.status_code, 429)
        # Người khác không bị ảnh hưởng.
        result = await main.create_feed_post("bob", "Bài của Bob", None)
        self.assertEqual(result["status"], "ok")

    async def test_list_feed_newest_first_with_cursor_pagination(self):
        created = []
        for index in range(5):
            result = await main.create_feed_post("alice", f"Bài {index}", None)
            created.append(result["post"]["id"])
        page_one = await main.list_feed("bob", limit=2, cursor="")
        self.assertEqual(
            [post["id"] for post in page_one["posts"]],
            [created[4], created[3]],
        )
        self.assertEqual(page_one["next_cursor"], created[3])
        page_two = await main.list_feed("bob", limit=2, cursor=page_one["next_cursor"])
        self.assertEqual(
            [post["id"] for post in page_two["posts"]],
            [created[2], created[1]],
        )
        page_three = await main.list_feed("bob", limit=2, cursor=page_two["next_cursor"])
        self.assertEqual([post["id"] for post in page_three["posts"]], [created[0]])
        self.assertIsNone(page_three["next_cursor"])
        with self.assertRaises(HTTPException) as error:
            await main.list_feed("bob", limit=2, cursor="khong-hop-le")
        self.assertEqual(error.exception.status_code, 400)

    async def test_like_toggle_counts_and_broadcast(self):
        post = _feed_post_document("alice")
        self.posts.documents = [post]
        post_id = str(post["_id"])
        liked = await main.toggle_feed_like(post_id, "bob")
        self.assertTrue(liked["liked"])
        self.assertEqual(liked["like_count"], 1)
        self.assertEqual(liked["my_reaction"], "love")
        # Thích lại cùng người thì bỏ thích, không đếm trùng.
        unliked = await main.toggle_feed_like(post_id, "bob")
        self.assertFalse(unliked["liked"])
        self.assertEqual(unliked["like_count"], 0)
        self.assertIsNone(unliked["my_reaction"])
        await main.toggle_feed_like(post_id, "bob")
        await main.toggle_feed_like(post_id, "carol")
        listed = await main.list_feed("bob", limit=10, cursor="")
        self.assertEqual(listed["posts"][0]["like_count"], 2)
        self.assertTrue(listed["posts"][0]["liked_by_me"])
        event = self.broadcast.await_args.args[0]
        self.assertEqual(event["type"], "feed_post_reaction")
        self.assertEqual(event["like_count"], 2)
        self.assertEqual(event["reaction_counts"], {"love": 2})

    async def test_comment_create_list_and_count(self):
        post = _feed_post_document("alice")
        self.posts.documents = [post]
        post_id = str(post["_id"])
        result = await main.create_feed_comment(
            post_id, "bob", main.FeedCommentSchema(text="  Đẹp quá!  ")
        )
        self.assertEqual(result["comment"]["text"], "Đẹp quá!")
        self.assertEqual(result["comment_count"], 1)
        await main.create_feed_comment(
            post_id, "alice", main.FeedCommentSchema(text="Cảm ơn bạn")
        )
        listed = await main.list_feed_comments(post_id, "carol", limit=50, cursor="")
        self.assertEqual(
            [comment["text"] for comment in listed["comments"]],
            ["Đẹp quá!", "Cảm ơn bạn"],
        )
        self.assertEqual(listed["comment_count"], 2)
        self.assertIsNone(listed["next_cursor"])
        event = self.broadcast.await_args.args[0]
        self.assertEqual(event["type"], "feed_comment_new")

    async def test_comment_delete_permissions(self):
        post = _feed_post_document("alice")
        self.posts.documents = [post]
        post_id = str(post["_id"])
        created = await main.create_feed_comment(
            post_id, "bob", main.FeedCommentSchema(text="Bình luận của Bob")
        )
        comment_id = created["comment"]["id"]
        # Người thứ ba không xóa được.
        with self.assertRaises(HTTPException) as error:
            await main.delete_feed_comment(post_id, comment_id, "carol")
        self.assertEqual(error.exception.status_code, 403)
        # Chủ bài xóa được bình luận trên bài của mình.
        result = await main.delete_feed_comment(post_id, comment_id, "alice")
        self.assertEqual(result["comment_count"], 0)
        self.assertEqual(self.comments.documents, [])
        # Người viết tự xóa bình luận của mình.
        created = await main.create_feed_comment(
            post_id, "bob", main.FeedCommentSchema(text="Lại là Bob")
        )
        result = await main.delete_feed_comment(post_id, created["comment"]["id"], "bob")
        self.assertEqual(result["comment_count"], 0)

    async def test_delete_only_own_post_removes_comments(self):
        post = _feed_post_document("alice")
        self.posts.documents = [post]
        post_id = str(post["_id"])
        await main.create_feed_comment(
            post_id, "bob", main.FeedCommentSchema(text="Hay!")
        )
        with self.assertRaises(HTTPException) as error:
            await main.delete_feed_post(post_id, "bob")
        self.assertEqual(error.exception.status_code, 403)
        result = await main.delete_feed_post(post_id, "alice")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.posts.documents, [])
        self.assertEqual(self.comments.documents, [])
        with self.assertRaises(HTTPException) as error:
            await main.toggle_feed_like(post_id, "bob")
        self.assertEqual(error.exception.status_code, 404)

    async def test_reaction_set_change_remove_and_counts(self):
        post = _feed_post_document("alice")
        self.posts.documents = [post]
        post_id = str(post["_id"])
        result = await main.react_to_feed_post(
            post_id, main.ReactionSchema(reaction="haha"), "bob"
        )
        self.assertEqual(result["my_reaction"], "haha")
        self.assertEqual(result["reaction_counts"], {"haha": 1})
        # Đổi sang love: vẫn một người một cảm xúc.
        result = await main.react_to_feed_post(
            post_id, main.ReactionSchema(reaction="love"), "bob"
        )
        self.assertEqual(result["my_reaction"], "love")
        self.assertEqual(result["reaction_count"], 1)
        self.assertEqual(result["reaction_counts"], {"love": 1})
        await main.react_to_feed_post(post_id, main.ReactionSchema(reaction="wow"), "carol")
        listed = await main.list_feed("bob", limit=10, cursor="")
        self.assertEqual(listed["posts"][0]["reaction_count"], 2)
        self.assertEqual(listed["posts"][0]["my_reaction"], "love")
        self.assertEqual(set(listed["posts"][0]["reactions_top"]), {"love", "wow"})
        detail = await main.list_feed_reactions(post_id, "alice")
        self.assertEqual(
            {(item["username"], item["reaction"]) for item in detail["reactions"]},
            {("bob", "love"), ("carol", "wow")},
        )
        # Bấm lại cùng loại thì bỏ.
        result = await main.react_to_feed_post(
            post_id, main.ReactionSchema(reaction="love"), "bob"
        )
        self.assertIsNone(result["my_reaction"])
        self.assertEqual(result["reaction_count"], 1)
        with self.assertRaises(Exception):
            main.ReactionSchema(reaction="khong-hop-le")

    async def test_legacy_likes_count_as_love(self):
        post = _feed_post_document("alice", likes=["bob", "carol"])
        self.posts.documents = [post]
        post_id = str(post["_id"])
        listed = await main.list_feed("bob", limit=10, cursor="")
        self.assertEqual(listed["posts"][0]["reaction_count"], 2)
        self.assertEqual(listed["posts"][0]["reaction_counts"], {"love": 2})
        self.assertEqual(listed["posts"][0]["my_reaction"], "love")
        # Bob đổi cảm xúc: like cũ của Bob không đếm trùng, Carol giữ love.
        result = await main.react_to_feed_post(
            post_id, main.ReactionSchema(reaction="angry"), "bob"
        )
        self.assertEqual(result["reaction_count"], 2)
        self.assertEqual(result["reaction_counts"], {"love": 1, "angry": 1})

    async def test_text_post_has_no_image(self):
        post = _feed_post_document("alice")
        self.posts.documents = [post]
        with self.assertRaises(HTTPException) as error:
            await main.get_feed_post_image(str(post["_id"]), "bob")
        self.assertEqual(error.exception.status_code, 404)



class FakeCollection2(FakeStoryCollection):
    """FakeStoryCollection + deleted_count/distinct/$setOnInsert cho tính năng mới."""

    async def delete_one(self, query):
        before = len(self.documents)
        await super().delete_one(query)
        class Result:
            deleted_count = before - len(self.documents)
        return Result()

    async def delete_many(self, query):
        before = len(self.documents)
        await super().delete_many(query)
        class Result:
            deleted_count = before - len(self.documents)
        return Result()

    async def distinct(self, field, filter=None):
        values = []
        for doc in self.documents:
            if filter and not _story_query_matches(doc, filter):
                continue
            value = doc.get(field)
            if value is not None and value not in values:
                values.append(value)
        return values

    async def update_one(self, query, update, upsert=False):
        for document in self.documents:
            if _story_query_matches(document, query):
                return await super().update_one(query, update, upsert=False)
        if upsert:
            document = {
                key: value for key, value in query.items()
                if not isinstance(value, dict)
            }
            document.update(update.get("$setOnInsert", {}))
            document.update(update.get("$set", {}))
            self.documents.append(document)
            class Result:
                modified_count = 1
                matched_count = 0
            return Result()
        return await super().update_one(query, update, upsert=False)


def _close_coro(coro):
    coro.close()


class PushTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.subs = FakeCollection2()
        self.config = FakeCollection2()
        self.users = FakeCollection2([
            {"username": "alice", "display_name": "Alice"},
            {"username": "bob", "display_name": "Bob"},
        ])
        main._vapid_cache.clear()
        self.patches = [
            patch.object(main, "push_subscription_collection", self.subs),
            patch.object(main, "push_config_collection", self.config),
            patch.object(main, "user_collection", self.users),
            patch.object(main, "VAPID_PRIVATE_KEY", ""),
            patch.object(main, "VAPID_PUBLIC_KEY", ""),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        main._vapid_cache.clear()

    def _subscription(self, endpoint="https://push.example.com/sub/1"):
        return main.PushSubscriptionSchema(
            endpoint=endpoint,
            keys={"auth": "auth-key-123", "p256dh": "p256dh-key-1234567890"},
        )

    async def test_vapid_generated_once_stored_and_private_not_exposed(self):
        first = await main.get_push_public_key("alice")
        second = await main.get_push_public_key("bob")
        self.assertEqual(first["public_key"], second["public_key"])
        self.assertEqual(len(main._b64url_decode(first["public_key"])), 65)
        self.assertNotIn("private", str(first).lower())
        self.assertEqual(len(self.config.documents), 1)
        # Khóa riêng đã lưu nhưng không nằm trong phản hồi API.
        self.assertIn("private_pem", self.config.documents[0])
        self.assertNotIn(self.config.documents[0]["private_pem"], str(first))

    async def test_vapid_from_env_private_key(self):
        public_key, private_pem = main._generate_vapid_keys()
        main._vapid_cache.clear()
        with patch.object(main, "VAPID_PRIVATE_KEY", private_pem):
            result = await main.get_push_public_key("alice")
        self.assertEqual(result["public_key"], public_key)

    async def test_subscribe_dedupe_moves_account_and_unsubscribe(self):
        await main.register_push_subscription(self._subscription(), "alice")
        await main.register_push_subscription(self._subscription(), "alice")
        self.assertEqual(len(self.subs.documents), 1)
        # Cùng trình duyệt đổi tài khoản: endpoint chuyển sang bob.
        await main.register_push_subscription(self._subscription(), "bob")
        self.assertEqual(len(self.subs.documents), 1)
        self.assertEqual(self.subs.documents[0]["username"], "bob")
        await main.unregister_push_subscription(
            main.PushUnsubscribeSchema(endpoint="https://push.example.com/sub/1"), "bob"
        )
        self.assertEqual(len(self.subs.documents), 0)

    def test_subscription_endpoint_must_be_public_https(self):
        for endpoint in ("http://push.example.com/x", "https://localhost/x"):
            with self.assertRaises(Exception):
                self._subscription(endpoint)

    async def test_send_push_success_and_expired_cleanup(self):
        await main.register_push_subscription(self._subscription(), "bob")
        with patch.object(main, "_send_web_push_sync", return_value=201) as sender:
            sent = await main.send_push_to_user("bob", "Alice", "Xin chào")
        self.assertEqual(sent, 1)
        payload = json.loads(sender.call_args[0][1])
        self.assertEqual(payload["body"], "Xin chào")
        with patch.object(main, "_send_web_push_sync", return_value=410):
            sent = await main.send_push_to_user("bob", "Alice", "Xin chào")
        self.assertEqual(sent, 0)
        self.assertEqual(len(self.subs.documents), 0)  # subscription hỏng đã dọn

    async def test_message_push_skips_sender_and_viewer(self):
        await main.register_push_subscription(self._subscription(), "bob")
        room = main.private_room_id("alice", "bob")
        with patch.object(main, "_send_web_push_sync", return_value=201) as sender, \
             patch.object(main.manager, "is_user_in_room", new=AsyncMock(return_value=False)):
            await main.push_new_chat_message(room, "alice", "Giá vàng sao rồi?")
        self.assertEqual(sender.call_count, 1)
        self.assertEqual(self.subs.documents[0]["username"], "bob")
        # Bob đang mở đúng cuộc trò chuyện: không báo trùng.
        with patch.object(main, "_send_web_push_sync", return_value=201) as sender, \
             patch.object(main.manager, "is_user_in_room", new=AsyncMock(return_value=True)):
            await main.push_new_chat_message(room, "alice", "Tin nữa")
        sender.assert_not_called()

    async def test_call_push_high_priority_short_ttl(self):
        await main.register_push_subscription(self._subscription(), "bob")
        room = main.private_room_id("alice", "bob")
        with patch.object(main, "_send_web_push_sync", return_value=201) as sender:
            await main.push_call_invite(room, "alice", {"bob", "alice"})
        self.assertEqual(sender.call_count, 1)  # không gửi cho người gọi
        args, kwargs = sender.call_args
        self.assertEqual(args[4], "high")
        self.assertEqual(args[5], main.PUSH_CALL_TTL_SECONDS)
        self.assertIn("Alice", json.loads(args[1])["body"])


class FriendFollowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.users = FakeCollection2([
            {"username": "alice", "display_name": "Alice", "avatar_url": "", "bio": ""},
            {"username": "bob", "display_name": "Bob", "avatar_url": "", "bio": ""},
            {"username": "carol", "display_name": "Carol", "avatar_url": "", "bio": ""},
            {"username": "goldbot", "display_name": "Bot", "avatar_url": "", "bio": ""},
        ])
        self.requests = FakeCollection2()
        self.follows = FakeCollection2()
        self.posts = FakeCollection2()
        self.stories = FakeCollection2()
        self.patches = [
            patch.object(main, "user_collection", self.users),
            patch.object(main, "friend_request_collection", self.requests),
            patch.object(main, "follow_collection", self.follows),
            patch.object(main, "feed_post_collection", self.posts),
            patch.object(main, "story_collection", self.stories),
            patch.object(main, "schedule_push", _close_coro),
            patch.object(main.manager, "send_to_user_anywhere", new=AsyncMock(return_value=True)),
            patch.object(main.manager, "broadcast_to_inboxes", new=AsyncMock()),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    async def test_friend_request_lifecycle(self):
        result = await main.send_friend_request_by_username(
            main.FriendTargetSchema(username="bob"), "alice"
        )
        self.assertEqual(result["relationship"]["friend_status"], "outgoing")
        self.assertEqual(
            (await main.relationship_status("bob", "alice"))["friend_status"], "incoming"
        )
        with self.assertRaises(HTTPException) as error:  # trùng
            await main.send_friend_request_by_username(
                main.FriendTargetSchema(username="bob"), "alice"
            )
        self.assertEqual(error.exception.status_code, 409)
        with self.assertRaises(HTTPException):  # tự kết bạn
            await main.send_friend_request_by_username(
                main.FriendTargetSchema(username="alice"), "alice"
            )
        # Hủy lời mời đã gửi rồi gửi lại, bob chấp nhận.
        await main.cancel_friend_request("bob", "alice")
        self.assertEqual(
            (await main.relationship_status("alice", "bob"))["friend_status"], "none"
        )
        await main.send_friend_request_by_username(
            main.FriendTargetSchema(username="bob"), "alice"
        )
        request_id = str(self.requests.documents[0]["_id"])
        await main.accept_friend_request(request_id, "bob")
        self.assertEqual(
            (await main.relationship_status("alice", "bob"))["friend_status"], "friends"
        )
        await main.unfriend("bob", "alice")
        self.assertEqual(
            (await main.relationship_status("alice", "bob"))["friend_status"], "none"
        )

    async def test_follow_unfollow_and_counts(self):
        result = await main.follow_user("bob", "alice")
        self.assertTrue(result["relationship"]["following"])
        await main.follow_user("bob", "alice")  # trùng không nhân đôi
        self.assertEqual(len(self.follows.documents), 1)
        self.assertTrue(
            (await main.relationship_status("bob", "alice"))["followed_by"]
        )
        await main.unfollow_user("bob", "alice")
        self.assertEqual(len(self.follows.documents), 0)

    async def test_suggestions_exclude_related_and_prioritize_active(self):
        import datetime
        self.posts.documents = [{"username": "carol"}]
        self.stories.documents = [{
            "username": "bob",
            "expires_at": datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(hours=2),
        }]
        suggestions = await main.friend_suggestions("alice")
        names = [item["username"] for item in suggestions]
        self.assertEqual(names, ["bob", "carol"])  # story hoạt động lên trước, bỏ bot/mình
        await main.send_friend_request_by_username(
            main.FriendTargetSchema(username="bob"), "alice"
        )
        names = [item["username"] for item in await main.friend_suggestions("alice")]
        self.assertEqual(names, ["carol"])

    async def test_feed_prioritizes_friends_and_following(self):
        from bson import ObjectId
        older_friend = {"_id": ObjectId(), "username": "bob", "caption": "bạn",
                        "content_type": "", "reactions": [], "likes": [],
                        "comment_count": 0}
        newer_stranger = {"_id": ObjectId(), "username": "carol", "caption": "lạ",
                          "content_type": "", "reactions": [], "likes": [],
                          "comment_count": 0}
        self.posts.documents = [newer_stranger, older_friend]
        self.requests.documents = [{
            "_id": ObjectId(), "sender": "alice", "recipient": "bob",
            "status": "accepted",
        }]
        with patch.object(main, "_feed_profiles", new=AsyncMock(return_value={})):
            listed = await main.list_feed("alice", limit=10)
        self.assertEqual(
            [post["username"] for post in listed["posts"]], ["bob", "carol"]
        )


MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 128


class FeedVideoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = FakeCollection2()
        self.users = FakeCollection2([{"username": "alice", "avatar_url": ""}])
        self.patches = [
            patch.object(main, "feed_post_collection", self.posts),
            patch.object(main, "user_collection", self.users),
            patch.object(main.manager, "broadcast_to_inboxes", new=AsyncMock()),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    async def test_create_video_post_with_poster_and_range_playback(self):
        result = await main.create_feed_post(
            "alice", "Video vàng hôm nay",
            FakeUpload(MP4_BYTES, "video/mp4"),
            FakeUpload(JPEG_BYTES, "image/jpeg"),
            12.5,
        )
        post = result["post"]
        self.assertTrue(post["has_video"])
        self.assertFalse(post["has_image"])
        self.assertTrue(post["poster_url"].endswith("/poster"))
        self.assertEqual(post["video_duration"], 12.5)

        class FakeRequest:
            headers = {"range": "bytes=4-9"}
        response = await main.get_feed_post_video(post["id"], FakeRequest(), "alice")
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.body, MP4_BYTES[4:10])
        self.assertIn("bytes 4-9/", response.headers["content-range"])

        poster = await main.get_feed_post_poster(post["id"], "alice")
        self.assertEqual(poster.body, JPEG_BYTES)

    def test_feed_post_route_points_to_create_feed_post(self):
        routes = [
            route for route in main.app.routes
            if getattr(route, "path", "") == "/api/feed"
            and "POST" in (getattr(route, "methods", None) or set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertIs(routes[0].endpoint, main.create_feed_post)

    async def test_video_limits_and_signature(self):
        with self.assertRaises(HTTPException) as error:  # quá dài
            await main.create_feed_post(
                "alice", "", FakeUpload(MP4_BYTES, "video/mp4"), None, 120,
            )
        self.assertEqual(error.exception.status_code, 400)
        with patch.object(main, "MAX_FEED_VIDEO_BYTES", 32):
            with self.assertRaises(HTTPException) as error:  # quá nặng
                await main.create_feed_post(
                    "alice", "", FakeUpload(MP4_BYTES, "video/mp4"), None, 5,
                )
            self.assertEqual(error.exception.status_code, 413)
        with self.assertRaises(HTTPException) as error:  # giả mạo video
            await main.create_feed_post(
                "alice", "", FakeUpload(b"not a video at all....", "video/mp4"), None, 5,
            )
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(len(self.posts.documents), 0)


class GoldAlertTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.alerts = FakeCollection2()
        self.messages = FakeCollection2()
        self.push = AsyncMock(return_value=1)
        self.patches = [
            patch.object(main, "gold_alert_collection", self.alerts),
            patch.object(main, "message_collection", self.messages),
            patch.object(main, "send_push_to_user", self.push),
            patch.object(main, "ensure_gold_bot_account", new=AsyncMock()),
            patch.object(main.manager, "broadcast_to_room", new=AsyncMock()),
            patch.object(main.manager, "send_to_user_anywhere", new=AsyncMock(return_value=True)),
            patch.object(main.manager, "is_user_in_room", new=AsyncMock(return_value=False)),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    async def _create(self, direction="above", target=3000, repeat=False):
        result = await main.create_gold_alert(
            main.GoldAlertSchema(direction=direction, target_price=target, repeat=repeat),
            "alice",
        )
        return result["alert"]

    async def test_alert_crud_and_toggle(self):
        alert = await self._create()
        listed = await main.list_gold_alerts("alice")
        self.assertEqual(len(listed["alerts"]), 1)
        toggled = await main.toggle_gold_alert(alert["id"], "alice")
        self.assertFalse(toggled["alert"]["active"])
        with self.assertRaises(HTTPException):  # người khác không xóa được
            await main.delete_gold_alert(alert["id"], "bob")
        await main.delete_gold_alert(alert["id"], "alice")
        self.assertEqual(len(self.alerts.documents), 0)

    async def test_one_time_alert_triggers_once_with_bot_message_and_push(self):
        await self._create(target=3000)
        ticker = {"available": True, "price": 3100.5}
        self.assertEqual(await main.check_personal_gold_alerts(ticker), 1)
        self.assertEqual(len(self.messages.documents), 1)
        message = self.messages.documents[0]
        self.assertEqual(message["sender"], "goldbot")
        self.assertEqual(message["room"], main.private_room_id("goldbot", "alice"))
        self.assertIn("3,000.00", message["content"])
        self.push.assert_awaited()
        # Chạm lại vẫn giá cao: cảnh báo một lần đã tắt, không báo trùng.
        self.assertEqual(await main.check_personal_gold_alerts(ticker), 0)
        self.assertEqual(len(self.messages.documents), 1)

    async def test_repeat_alert_rearms_after_crossing_back(self):
        await self._create(direction="below", target=2900, repeat=True)
        self.assertEqual(
            await main.check_personal_gold_alerts({"available": True, "price": 2850}), 1
        )
        self.assertEqual(
            await main.check_personal_gold_alerts({"available": True, "price": 2840}), 0
        )
        self.assertEqual(
            await main.check_personal_gold_alerts({"available": True, "price": 2950}), 0
        )
        self.assertEqual(
            await main.check_personal_gold_alerts({"available": True, "price": 2880}), 1
        )
        self.assertEqual(len(self.messages.documents), 2)


class AppIconTests(unittest.IsolatedAsyncioTestCase):
    """Icon PWA nhúng base64 trong app_icons.py, backend phục vụ PNG thật
    tại đúng URL manifest/service worker tham chiếu (không cần file vật lý)."""

    async def test_icon_endpoints_return_png_with_declared_size(self):
        import struct

        for size, handler in (
            (192, main.get_app_icon_192),
            (512, main.get_app_icon_512),
        ):
            response = await handler()
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.media_type, "image/png")
            self.assertTrue(response.body.startswith(b"\x89PNG\r\n\x1a\n"))
            width, height = struct.unpack(">II", response.body[16:24])
            self.assertEqual((width, height), (size, size))

    def test_icon_routes_registered_before_static_mount(self):
        paths = [getattr(route, "path", "") for route in main.app.routes]
        mount_index = next(
            index
            for index, route in enumerate(main.app.routes)
            if getattr(route, "name", "") == "frontend"
        )
        self.assertIn("/icon-192.png", paths)
        self.assertIn("/icon-512.png", paths)
        self.assertLess(paths.index("/icon-192.png"), mount_index)
        self.assertLess(paths.index("/icon-512.png"), mount_index)


if __name__ == "__main__":
    unittest.main()
