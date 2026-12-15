from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import main
from routers import subclass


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

    def test_root_hides_experiment_classes_from_non_owner(self) -> None:
        rows = [self.public_class, self.experiment_class]
        with (
            patch("app.main.get_subclasses_by_pcid", return_value=rows),
            patch("app.main.has_experiment_access", return_value=False),
        ):
            result = main.read_root_subclasses(member=self.member, db=self.db)

        self.assertEqual(result, [self.public_class])

    def test_root_returns_experiment_classes_to_owner(self) -> None:
        rows = [self.public_class, self.experiment_class]
        with (
            patch("app.main.get_subclasses_by_pcid", return_value=rows),
            patch("app.main.has_experiment_access", return_value=True),
        ):
            result = main.read_root_subclasses(member=self.member, db=self.db)

        self.assertEqual(result, rows)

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
