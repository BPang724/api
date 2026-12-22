from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import main
from core.db import get_db
from core.security import get_current_member
from repositories.subclasses import delete_annotation_playlist, get_subclasses_by_pcid
from routers import subclass
from schemas.subclasses import PlaylistCreate


class ItemApiTests(TestCase):
    def setUp(self) -> None:
        self.client = TestClient(main.app)

    def test_post_items_returns_validated_item(self) -> None:
        response = self.client.post(
            "/api/items",
            json={"name": "Notebook", "price": 120.5},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"name": "Notebook", "price": 120.5},
        )

    def test_post_items_rejects_invalid_price(self) -> None:
        response = self.client.post(
            "/api/items",
            json={"name": "Notebook", "price": "not-a-number"},
        )

        self.assertEqual(response.status_code, 422)


class DirectoryAccessTests(TestCase):
    def setUp(self) -> None:
        self.member = SimpleNamespace(id=12)
        self.db = object()
        self.public_class = {
            "cid": 10,
            "requires_experiment_access": False,
        }
        self.experiment_class = {
            "cid": 20,
            "requires_experiment_access": True,
        }

    def test_subclass_endpoint_requires_authentication(self) -> None:
        response = TestClient(main.app).get("/api/subclass/pcid/0")

        self.assertEqual(response.status_code, 401)

    def test_subclass_endpoint_returns_view_rows_when_authenticated(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_current_member] = lambda: self.member
        self.addCleanup(main.app.dependency_overrides.clear)

        with (
            patch(
                "routers.subclass.get_class_requires_experiment_access",
                return_value=False,
            ),
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                return_value=[self.public_class],
            ),
            patch(
                "routers.subclass.has_experiment_access",
                return_value=False,
            ),
        ):
            response = TestClient(main.app).get("/api/subclass/pcid/10")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [self.public_class])

    def test_root_hides_experiment_classes_from_non_owner(self) -> None:
        rows = [self.public_class, self.experiment_class]
        with (
            patch("app.main.get_subclasses_by_pcid", return_value=rows),
            patch("app.main.has_experiment_access", return_value=False),
            patch("app.main.experiment_object_ids_enabled", return_value=False),
        ):
            result = main.read_root_subclasses(member=self.member, db=self.db)

        self.assertEqual(result, [self.public_class])

    def test_root_returns_experiment_classes_to_owner(self) -> None:
        rows = [self.public_class, self.experiment_class]
        with (
            patch("app.main.get_subclasses_by_pcid", return_value=rows),
            patch("app.main.has_experiment_access", return_value=True),
            patch("app.main.experiment_object_ids_enabled", return_value=False),
        ):
            result = main.read_root_subclasses(member=self.member, db=self.db)

        self.assertEqual(result, rows)

    def test_root_advertises_opted_in_experiment_objects(self) -> None:
        rows = [self.experiment_class]
        with (
            patch("app.main.get_subclasses_by_pcid", return_value=rows),
            patch("app.main.has_experiment_access", return_value=True),
            patch("app.main.experiment_object_ids_enabled", return_value=True),
        ):
            result = main.read_root_subclasses(member=self.member, db=self.db)

        self.assertEqual(result, [{**self.experiment_class, "experiment_object_ids": True}])
        self.assertNotIn("experiment_object_ids", self.experiment_class)

    def test_subclass_child_flag_respects_restricted_children(self) -> None:
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.execute(text("ATTACH DATABASE ':memory:' AS public"))
            connection.execute(text("""
                CREATE TABLE public.vd_subclass (
                    pcid integer, parent_name text, cid integer, child_name text,
                    requires_experiment_access boolean
                )
            """))
            connection.execute(text("""
                INSERT INTO public.vd_subclass VALUES
                    (0, 'Root', 1, 'Public', false),
                    (1, 'Public', 2, 'Restricted', true)
            """))
            with Session(bind=connection) as db:
                public = get_subclasses_by_pcid(db, 0, include_restricted=False)
                owner = get_subclasses_by_pcid(db, 0, include_restricted=True)
            self.assertFalse(public[0]["has_children"])
            self.assertTrue(owner[0]["has_children"])

    def test_overview_requires_experiment_access(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_current_member] = lambda: self.member
        self.addCleanup(main.app.dependency_overrides.clear)
        with patch("core.security.has_experiment_access", return_value=False):
            response = TestClient(main.app).get("/api/overview")
        self.assertEqual(response.status_code, 403)

    def test_overview_returns_results_without_using_co(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_current_member] = lambda: self.member
        self.addCleanup(main.app.dependency_overrides.clear)
        row = {
            "experiment_count": 1,
            "experiment_id": "exp_test",
            "experiment_name": "Test",
            "playlist_id": None,
            "playlist_name": None,
            "precision": None,
            "recall": None,
            "f1": None,
        }
        with (
            patch("core.security.has_experiment_access", return_value=True),
            patch("routers.experiments.get_experiment_overview", return_value=[row]),
            patch("app.main.get_co_by_cid") as get_co,
        ):
            response = TestClient(main.app).get("/api/overview")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "experiment_count": 1,
            "experiments": [{key: value for key, value in row.items() if key != "experiment_count"}],
        })
        get_co.assert_not_called()

    def test_subclass_rejects_restricted_parent(self) -> None:
        with (
            patch(
                "routers.subclass.get_class_requires_experiment_access",
                return_value=True,
            ),
            patch("routers.subclass.has_experiment_access", return_value=False),
            patch("routers.subclass.get_subclasses_by_pcid") as get_children,
        ):
            with self.assertRaises(HTTPException) as raised:
                subclass.read_subclasses_by_pcid(
                    id=20,
                    member=self.member,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 403)
        get_children.assert_not_called()

    def test_subclass_hides_restricted_children_from_non_owner(self) -> None:
        rows = [self.public_class, self.experiment_class]
        with (
            patch(
                "routers.subclass.get_class_requires_experiment_access",
                return_value=False,
            ),
            patch("routers.subclass.has_experiment_access", return_value=False),
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                return_value=rows,
            ),
        ):
            result = subclass.read_subclasses_by_pcid(
                id=10,
                member=self.member,
                db=self.db,
            )

        self.assertEqual(result, [self.public_class])

    def test_co_rejects_restricted_class_from_non_owner(self) -> None:
        with (
            patch(
                "app.main.get_class_requires_experiment_access",
                return_value=True,
            ),
            patch("app.main.has_experiment_access", return_value=False),
            patch("app.main.get_co_by_cid") as get_co,
        ):
            with self.assertRaises(HTTPException) as raised:
                main.read_root_co_by_cid(
                    cid=20,
                    member=self.member,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 403)
        get_co.assert_not_called()

    def test_co_returns_empty_for_unknown_class(self) -> None:
        with (
            patch(
                "app.main.get_class_requires_experiment_access",
                return_value=None,
            ),
            patch("app.main.get_co_by_cid") as get_co,
        ):
            result = main.read_root_co_by_cid(
                cid=999,
                member=self.member,
                db=self.db,
            )

        self.assertEqual(result, [])
        get_co.assert_not_called()

    def test_co_returns_class_object_data_for_restricted_directory(self) -> None:
        rows = [{"cid": 20}]
        with (
            patch("app.main.get_class_requires_experiment_access", return_value=True),
            patch("app.main.has_experiment_access", return_value=True),
            patch("app.main.get_co_by_cid", return_value=rows) as get_co,
        ):
            result = main.read_root_co_by_cid(cid=20, member=self.member, db=self.db)

        self.assertEqual(result, rows)
        get_co.assert_called_once_with(self.db, 20)

    def test_create_playlist_adds_class_under_annotation_directory(self) -> None:
        annotation_directory = {
            "cid": 5,
            "child_name": "影片標註",
            "requires_experiment_access": True,
        }
        created_playlist = {
            "pcid": 5,
            "parent_name": "影片標註",
            "cid": 21,
            "child_name": "Week 1",
            "requires_experiment_access": True,
        }
        with (
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                side_effect=[[annotation_directory], []],
            ),
            patch(
                "routers.subclass.create_annotation_playlist",
                return_value=created_playlist,
            ) as create_class,
        ):
            result = subclass.create_playlist(
                playlist=PlaylistCreate(name="  Week 1  "),
                id=5,
                db=self.db,
            )

        self.assertEqual(result, created_playlist)
        create_class.assert_called_once_with(self.db, 5, "Week 1")

    def test_create_playlist_rejects_duplicate_name(self) -> None:
        annotation_directory = {
            "cid": 5,
            "child_name": "影片標註",
            "requires_experiment_access": True,
        }
        existing_playlist = {"child_name": "Week 1"}
        with (
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                side_effect=[[annotation_directory], [existing_playlist]],
            ),
            patch("routers.subclass.create_annotation_playlist") as create_class,
        ):
            with self.assertRaises(HTTPException) as raised:
                subclass.create_playlist(
                    playlist=PlaylistCreate(name="Week 1"),
                    id=5,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 409)
        create_class.assert_not_called()

    def test_create_playlist_rejects_non_annotation_parent(self) -> None:
        annotation_directory = {
            "cid": 5,
            "child_name": "影片標註",
            "requires_experiment_access": True,
        }
        with (
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                return_value=[annotation_directory],
            ),
            patch("routers.subclass.create_annotation_playlist") as create_class,
        ):
            with self.assertRaises(HTTPException) as raised:
                subclass.create_playlist(
                    playlist=PlaylistCreate(name="Week 1"),
                    id=6,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 404)
        create_class.assert_not_called()

    def test_delete_playlist_removes_only_annotation_child(self) -> None:
        annotation_directory = {
            "cid": 5,
            "child_name": "影片標註",
            "requires_experiment_access": True,
        }
        playlist = {"cid": 21, "child_name": "Week 1"}
        with (
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                side_effect=[
                    [annotation_directory],
                    [playlist],
                    [],
                ],
            ),
            patch(
                "routers.subclass.delete_annotation_playlist",
                return_value=True,
            ) as delete_class,
        ):
            response = subclass.delete_playlist(
                id=5,
                cid=21,
                db=self.db,
            )

        self.assertEqual(response.status_code, 204)
        delete_class.assert_called_once_with(self.db, 5, 21)

    def test_delete_playlist_rejects_class_with_child_directories(self) -> None:
        annotation_directory = {
            "cid": 5,
            "child_name": "影片標註",
            "requires_experiment_access": True,
        }
        playlist = {"cid": 21, "child_name": "Week 1"}
        child_directory = {"cid": 22, "child_name": "Nested"}
        with (
            patch(
                "routers.subclass.get_subclasses_by_pcid",
                side_effect=[
                    [annotation_directory],
                    [playlist],
                    [child_directory],
                ],
            ),
            patch("routers.subclass.delete_annotation_playlist") as delete_class,
        ):
            with self.assertRaises(HTTPException) as raised:
                subclass.delete_playlist(
                    id=5,
                    cid=21,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 409)
        delete_class.assert_not_called()

    def test_playlist_delete_uses_scoped_database_function(self) -> None:
        db = Mock()
        db.execute.return_value.scalar_one.return_value = True

        deleted = delete_annotation_playlist(db, 5, 21)

        self.assertTrue(deleted)
        statements = [str(call.args[0]) for call in db.execute.call_args_list]
        self.assertEqual(len(statements), 1)
        self.assertIn("public.delete_annotation_playlist", statements[0])
        self.assertFalse(
            any("DELETE FROM public.object" in sql for sql in statements)
        )
        db.commit.assert_called_once_with()

    def test_playlist_name_is_trimmed_and_cannot_be_blank(self) -> None:
        self.assertEqual(PlaylistCreate(name="  Week 1  ").name, "Week 1")
        with self.assertRaises(ValueError):
            PlaylistCreate(name="   ")
