"""
Testes do pacote offline (código em texto claro, escopo, cache de bundle).
Execução: python -m unittest tests.test_offline_pack_service
"""
import base64
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from app.services.mobile import offline_pack_service as svc
from app.services.mobile.ddl import get_mobile_tables_ddl


class TestOfflinePackDDL(unittest.TestCase):
    def test_ddl_has_activation_code(self):
        sql = get_mobile_tables_ddl("city_test123")
        self.assertIn("activation_code", sql)


class TestOfflinePackQrCode(unittest.TestCase):
    def test_build_qr_png_base64_decodes_as_png(self):
        b64 = svc.build_offline_pack_qr_png_base64("ABCD-EFGH-JKLM")
        raw = base64.b64decode(b64)
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")

    def test_qrcode_api_dict_matches_code(self):
        pack = MagicMock()
        pack.id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        pack.activation_code = "WXYZ-2345-6789"
        payload = svc.offline_pack_qrcode_api_dict(pack)
        self.assertEqual(payload["code"], "WXYZ-2345-6789")
        self.assertEqual(payload["offline_pack_id"], str(pack.id))
        self.assertTrue(payload["qr_code_data_url"].startswith("data:image/png;base64,"))
        self.assertEqual(
            payload["qr_code_data_url"],
            f"data:image/png;base64,{payload['qr_code_png_base64']}",
        )

    def test_qrcode_without_activation_code_raises(self):
        pack = MagicMock()
        pack.id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        pack.activation_code = None
        with self.assertRaises(ValueError):
            svc.offline_pack_qrcode_api_dict(pack)


class TestOfflinePackCodeHelpers(unittest.TestCase):
    def test_format_and_normalize_roundtrip(self):
        raw = "ABCD-EFGH-JKLM"
        norm = svc.normalize_mobile_input_code(raw)
        self.assertEqual(len(norm), 12)
        self.assertEqual(svc.format_code(norm), "ABCD-EFGH-JKLM")

    def test_registry_lookup_key_is_plain(self):
        norm = "ABCDEFGHJKLM"
        self.assertEqual(svc.registry_lookup_key(norm), norm)
        self.assertNotEqual(svc.registry_lookup_key(norm), svc.hash_code(norm))

    def test_schema_name_to_city_id_roundtrip(self):
        city_id = "9a2f95ed-9f70-4863-a5f1-1b6c6c262b0d"
        from app.utils.tenant_middleware import city_id_to_schema_name

        schema = city_id_to_schema_name(city_id)
        self.assertEqual(svc._schema_name_to_city_id(schema), city_id)


class TestEnsureRegistryRow(unittest.TestCase):
    @patch.object(svc, "MobileOfflinePackRegistry")
    @patch.object(svc, "db")
    def test_raises_when_row_not_readable_after_insert(self, mock_db, mock_reg_model):
        mock_reg_model.query.filter_by.return_value.first.return_value = None
        mock_db.session.execute.return_value = None
        mock_db.session.flush.return_value = None

        with self.assertRaises(RuntimeError) as ctx:
            svc.ensure_registry_row(
                "city-1",
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "D5RACFXUWW9R",
            )
        self.assertIn("índice público", str(ctx.exception).lower())
        mock_db.session.execute.assert_called_once()

    @patch.object(svc, "MobileOfflinePackRegistry")
    @patch.object(svc, "db")
    def test_returns_existing_matching_row(self, mock_db, mock_reg_model):
        existing = MagicMock()
        existing.pack_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        existing.city_id = "city-1"
        mock_reg_model.query.filter_by.return_value.first.return_value = existing

        got = svc.ensure_registry_row(
            "city-1",
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "D5RACFXUWW9R",
        )
        self.assertIs(got, existing)
        mock_db.session.execute.assert_not_called()


class TestRecoverRegistry(unittest.TestCase):
    @patch.object(svc, "ensure_registry_row")
    @patch.object(svc, "_find_packs_in_city_schemas")
    @patch.object(svc, "find_registry_by_normalized", return_value=None)
    def test_recover_writes_plain_key_from_activation_hit(
        self, _find_reg, mock_find_packs, mock_ensure
    ):
        mock_find_packs.return_value = [
            ("city-1", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        ]
        expected = MagicMock()
        mock_ensure.return_value = expected

        got = svc.recover_registry_for_normalized("D5RACFXUWW9R")
        self.assertIs(got, expected)
        mock_ensure.assert_called_once_with(
            "city-1",
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "D5RACFXUWW9R",
        )

    @patch.object(svc, "ensure_registry_row")
    @patch.object(svc, "_find_packs_in_city_schemas")
    @patch.object(svc, "find_registry_by_normalized", return_value=None)
    def test_recover_ambiguous_returns_none(
        self, _find_reg, mock_find_packs, mock_ensure
    ):
        mock_find_packs.return_value = [
            ("city-1", "pack-1"),
            ("city-2", "pack-2"),
        ]
        got = svc.recover_registry_for_normalized("D5RACFXUWW9R")
        self.assertIsNone(got)
        mock_ensure.assert_not_called()

    @patch.object(svc, "ensure_registry_row")
    @patch.object(svc, "resolve_school_ids")
    @patch.object(svc, "MobileOfflinePackRegistry")
    @patch.object(svc, "MobileOfflinePackCode")
    @patch.object(svc, "db")
    def test_register_aborts_when_ensure_fails(
        self, mock_db, mock_pack_model, mock_reg_model, _resolve, mock_ensure
    ):
        mock_pack_model.query.filter_by.return_value.first.return_value = None
        mock_reg_model.query.filter_by.return_value.first.return_value = None
        mock_db.session.add = MagicMock()
        mock_db.session.flush = MagicMock()
        mock_ensure.side_effect = RuntimeError(
            "falha ao registar índice público do código; o pacote não ficaria resgatável no app"
        )

        with self.assertRaises(RuntimeError) as ctx:
            svc.register_offline_pack(
                city_id="city-1",
                created_by_user_id="user-1",
                scope={"school_ids": ["s1"]},
                max_redemptions=10,
                ttl_hours=48,
            )
        self.assertIn("índice público", str(ctx.exception).lower())


class TestRedeemStudentKeys(unittest.TestCase):
    @patch.object(svc, "_enrolled_student_ids", return_value={"fica", "sem-vinculo"})
    def test_student_without_test_link_stays_when_still_enrolled(self, _enrolled):
        keys = svc.redeem_student_keys(
            ["school-1"],
            [("fica", "prova-1")],
            [],
            [],
            None,
            None,
        )
        self.assertEqual(keys, ["fica", "sem-vinculo"])

    @patch.object(svc, "_enrolled_student_ids", return_value=set())
    def test_linked_student_stays_even_outside_enrollment_query(self, _enrolled):
        keys = svc.redeem_student_keys(
            ["school-1"],
            [],
            [("gabarito-aluno", "gab-1")],
            [],
            {"turma-1"},
            None,
        )
        self.assertEqual(keys, ["gabarito-aluno"])


class TestInvalidatePackBundleCache(unittest.TestCase):
    def test_clears_resolved_versions(self):
        pack = MagicMock()
        pack.scope_json = {
            "type": "custom",
            "school_ids": ["s1"],
            "_resolved": {
                "sync_bundle_version_by_school": {"s1": 1},
                "bundle_valid_until_min": "2026-01-01T00:00:00Z",
                "redeem_student_ids": ["stu-1"],
            },
        }
        svc.invalidate_pack_bundle_cache(pack)
        self.assertNotIn(
            "sync_bundle_version_by_school",
            pack.scope_json.get("_resolved", {}),
        )
        self.assertNotIn(
            "redeem_student_ids",
            pack.scope_json.get("_resolved", {}),
        )


class TestUpdateOfflinePackValidation(unittest.TestCase):
    def test_expired_without_ttl_raises(self):
        pack = MagicMock()
        pack.revoked_at = None
        pack.expires_at = datetime.utcnow() - timedelta(hours=1)
        pack.scope_json = {"type": "municipality"}
        with self.assertRaises(ValueError) as ctx:
            svc.update_offline_pack(
                pack=pack,
                city_id="city-1",
                scope={"type": "municipality"},
            )
        self.assertIn("expirado", str(ctx.exception).lower())

    @patch.object(svc, "resolve_school_ids")
    @patch.object(svc, "invalidate_pack_bundle_cache")
    @patch.object(svc, "_sync_cached_pack_generations_to_pack_expiry")
    @patch.object(svc, "db")
    def test_scope_update_invalidates_cache(
        self, mock_db, mock_sync_expiry, mock_invalidate, mock_resolve
    ):
        pack = MagicMock()
        pack.revoked_at = None
        pack.expires_at = datetime.utcnow() + timedelta(hours=24)
        pack.scope_json = {"type": "custom", "school_ids": ["a"]}
        new_scope = {"type": "custom", "school_ids": ["a", "b"]}
        svc.update_offline_pack(
            pack=pack,
            city_id="city-1",
            scope=new_scope,
        )
        mock_resolve.assert_called_once()
        mock_invalidate.assert_called_once_with(pack)
        self.assertEqual(pack.scope_json, new_scope)
        mock_sync_expiry.assert_not_called()

    @patch.object(svc, "db")
    def test_ttl_update_syncs_bundle_generations(self, mock_db):
        pack = MagicMock()
        pack.revoked_at = None
        pack.expires_at = datetime.utcnow() + timedelta(hours=72)
        pack.scope_json = {"type": "municipality"}
        with patch.object(svc, "_sync_cached_pack_generations_to_pack_expiry") as mock_sync:
            svc.update_offline_pack(
                pack=pack,
                city_id="city-1",
                ttl_hours=96,
            )
            mock_sync.assert_called_once_with(pack)


class TestResolvePackExpiresAt(unittest.TestCase):
    def test_expires_at_future_valid(self):
        target = datetime.utcnow() + timedelta(hours=36)
        resolved = svc._resolve_pack_expires_at(
            expires_at=target.isoformat() + "Z",
        )
        self.assertIsNotNone(resolved)
        self.assertAlmostEqual(
            resolved.timestamp(), target.timestamp(), delta=2
        )

    def test_expires_at_past_raises(self):
        past = (datetime.utcnow() - timedelta(hours=1)).isoformat() + "Z"
        with self.assertRaises(ValueError) as ctx:
            svc._resolve_pack_expires_at(expires_at=past)
        self.assertIn("posterior", str(ctx.exception).lower())

    def test_expires_at_beyond_14_days_raises(self):
        far = (datetime.utcnow() + timedelta(days=15)).isoformat() + "Z"
        with self.assertRaises(ValueError) as ctx:
            svc._resolve_pack_expires_at(expires_at=far)
        self.assertIn("14 dias", str(ctx.exception).lower())

    def test_expires_at_wins_over_ttl_hours(self):
        target = datetime.utcnow() + timedelta(hours=10)
        resolved = svc._resolve_pack_expires_at(
            expires_at=target.isoformat() + "Z",
            ttl_hours=96,
        )
        self.assertAlmostEqual(
            resolved.timestamp(), target.timestamp(), delta=2
        )

    def test_ttl_hours_fallback(self):
        before = datetime.utcnow()
        resolved = svc._resolve_pack_expires_at(ttl_hours=24)
        after = datetime.utcnow()
        self.assertGreaterEqual(resolved, before + timedelta(hours=24))
        self.assertLessEqual(resolved, after + timedelta(hours=24))


class TestUpdateOfflinePackExpiresAt(unittest.TestCase):
    @patch.object(svc, "db")
    def test_renew_expired_with_expires_at(self, mock_db):
        pack = MagicMock()
        pack.revoked_at = None
        pack.expires_at = datetime.utcnow() - timedelta(hours=1)
        pack.scope_json = {"type": "municipality"}
        target = datetime.utcnow() + timedelta(hours=48)
        with patch.object(
            svc, "_sync_cached_pack_generations_to_pack_expiry"
        ) as mock_sync:
            svc.update_offline_pack(
                pack=pack,
                city_id="city-1",
                expires_at=target.isoformat() + "Z",
            )
            mock_sync.assert_called_once_with(pack)
        self.assertAlmostEqual(
            pack.expires_at.timestamp(), target.timestamp(), delta=2
        )

    @patch.object(svc, "db")
    def test_expires_at_preferred_when_both_sent(self, mock_db):
        pack = MagicMock()
        pack.revoked_at = None
        pack.expires_at = datetime.utcnow() + timedelta(hours=12)
        pack.scope_json = {"type": "municipality"}
        target = datetime.utcnow() + timedelta(hours=8)
        with patch.object(svc, "_sync_cached_pack_generations_to_pack_expiry"):
            svc.update_offline_pack(
                pack=pack,
                city_id="city-1",
                expires_at=target.isoformat() + "Z",
                ttl_hours=200,
            )
        self.assertAlmostEqual(
            pack.expires_at.timestamp(), target.timestamp(), delta=2
        )


class TestRedeemOfflinePackPageFastPath(unittest.TestCase):
    @patch.object(svc, "serialize_student_for_bundle", return_value={"id": "s1"})
    @patch.object(svc, "student_bundle_query_options")
    @patch.object(svc, "Student")
    @patch.object(svc, "MobileOfflinePackRedeemDevice")
    @patch.object(svc, "build_tests_questions_payload")
    @patch.object(svc, "collect_filtered_scope")
    def test_page_two_skips_questions_payload(
        self,
        mock_scope,
        mock_build_tests,
        mock_redeem_device,
        mock_student,
        mock_query_opts,
        mock_serialize,
    ):
        pack = MagicMock()
        pack.id = "pack-1"
        pack.revoked_at = None
        pack.expires_at = datetime.utcnow() + timedelta(hours=24)
        pack.scope_json = {
            "type": "municipality",
            "_resolved": {
                "sync_bundle_version_by_school": {"sch-1": 3},
                "bundle_valid_until_min": "2026-12-31T23:59:59Z",
                "redeem_student_ids": ["s1"],
            },
        }

        mock_redeem_device.query.filter_by.return_value.first.return_value = MagicMock()

        base_query = MagicMock()
        mock_student.query.filter.return_value = base_query

        eligible = MagicMock()
        eligible.order_by.return_value = eligible
        eligible.count.return_value = 1
        eligible.offset.return_value.limit.return_value.all.return_value = [MagicMock()]
        mock_query_opts.return_value = eligible

        body = svc.redeem_offline_pack_page(
            pack=pack,
            device_id="00000000-0000-4000-8000-000000000001",
            page=2,
            page_size=50,
            city_id="city-1",
        )

        mock_build_tests.assert_not_called()
        mock_scope.assert_not_called()
        self.assertEqual(body["tests"], {})
        self.assertEqual(body["questions_by_test"], {})
        self.assertEqual(body["student_test_links"], [])
        self.assertTrue(body["includes_full_payload"] is False)
        self.assertEqual(body["students"], [{"id": "s1"}])


class TestDeleteOfflinePacksBulk(unittest.TestCase):
    def test_empty_ids_raises(self):
        with self.assertRaises(ValueError):
            svc.delete_offline_packs_bulk([], {"id": "u1", "role": "admin"})

    def test_too_many_ids_raises(self):
        ids = [f"id-{i}" for i in range(svc._BULK_DELETE_MAX + 1)]
        with self.assertRaises(ValueError):
            svc.delete_offline_packs_bulk(ids, {"id": "u1", "role": "admin"})

    @patch.object(svc, "delete_offline_pack")
    @patch.object(svc, "get_offline_pack_by_id")
    def test_bulk_deletes_found_only(self, mock_get, mock_delete):
        user = {"id": "user-1", "role": "admin"}
        pack = MagicMock()
        pack.id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

        def lookup(pid):
            if pid == str(pack.id):
                return pack
            return None

        mock_get.side_effect = lookup
        result = svc.delete_offline_packs_bulk(
            [str(pack.id), "00000000-0000-0000-0000-000000000099", str(pack.id)],
            user,
        )
        self.assertEqual(result["deleted"], [str(pack.id)])
        self.assertEqual(
            result["not_found"], ["00000000-0000-0000-0000-000000000099"]
        )
        self.assertEqual(result["forbidden"], [])
        mock_delete.assert_called_once_with(pack)

    @patch.object(svc, "delete_offline_pack")
    @patch.object(svc, "get_offline_pack_by_id")
    def test_bulk_forbidden_for_non_creator(self, mock_get, mock_delete):
        pack = MagicMock()
        pack.id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        pack.created_by_user_id = "other-user"
        mock_get.return_value = pack
        user = {"id": "user-1", "role": "aplicador"}
        result = svc.delete_offline_packs_bulk([str(pack.id)], user)
        self.assertEqual(result["deleted"], [])
        self.assertEqual(result["forbidden"], [str(pack.id)])
        mock_delete.assert_not_called()

    def test_can_manage_admin_any_pack(self):
        pack = MagicMock()
        pack.created_by_user_id = "other"
        self.assertTrue(
            svc.can_manage_offline_pack(pack, {"id": "a", "role": "admin"})
        )

    def test_can_manage_creator_only(self):
        pack = MagicMock()
        pack.created_by_user_id = "user-1"
        self.assertTrue(
            svc.can_manage_offline_pack(pack, {"id": "user-1", "role": "coordenador"})
        )
        self.assertFalse(
            svc.can_manage_offline_pack(pack, {"id": "user-2", "role": "aplicador"})
        )


class TestSchoolsExcludedForMissingStudents(unittest.TestCase):
    def test_mixed_schools_warns_only_the_empty_ones(self):
        from app.services.mobile.socioeconomic_form_mobile_service import (
            schools_excluded_for_missing_students,
        )

        linked = {f"s{i}" for i in range(10)}
        placements = {
            f"s{i}": [("class-a", "grade-1")] for i in range(5)
        }
        missing = schools_excluded_for_missing_students(
            linked,
            selected_grades=["grade-1"],
            placements_by_school=placements,
        )
        self.assertEqual(missing, [f"s{i}" for i in range(5, 10)])

    def test_form_with_no_students_anywhere_has_no_per_school_warning(self):
        from app.services.mobile.socioeconomic_form_mobile_service import (
            schools_excluded_for_missing_students,
        )

        missing = schools_excluded_for_missing_students(
            {"s1", "s2"},
            selected_grades=["grade-1"],
            placements_by_school={},
        )
        self.assertIsNone(missing)

    def test_school_with_students_outside_the_form_class_is_excluded(self):
        from app.services.mobile.socioeconomic_form_mobile_service import (
            schools_excluded_for_missing_students,
        )

        missing = schools_excluded_for_missing_students(
            {"araci", "pedro"},
            selected_classes=["turma-com-aluno"],
            selected_grades=["suporte-1"],
            placements_by_school={
                "araci": [("outra-turma", "suporte-1")],
                "pedro": [("turma-com-aluno", "suporte-1")],
            },
        )
        self.assertEqual(missing, ["araci"])


if __name__ == "__main__":
    unittest.main()
