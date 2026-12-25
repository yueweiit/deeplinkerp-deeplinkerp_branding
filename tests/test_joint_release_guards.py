"""Pure receipt/schema safety tests; native DDL is tested separately on MariaDB."""

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).parents[1]


class JointReleaseGuardTests(unittest.TestCase):
	def test_fixed_base_rejects_layer_changes_outside_branding_whiteouts_and_links(self):
		guard = self.module()
		root = "home/frappe/frappe-bench/apps/deeplinkerp_branding/deeplinkerp_branding"
		guard.verify_branding_layer_member(tarfile.TarInfo(root + "/hooks.py"))
		for path, kind in (
			("etc/nginx/nginx.conf", tarfile.REGTYPE),
			(root + "/.wh.old", tarfile.REGTYPE),
			(root + "/link", tarfile.SYMTYPE),
			("home/frappe/frappe-bench/env/pyvenv.cfg", tarfile.REGTYPE),
		):
			member = tarfile.TarInfo(path)
			member.type = kind
			with self.subTest(path=path), self.assertRaises(AssertionError):
				guard.verify_branding_layer_member(member)

	def test_fixed_build_base_requires_equivalent_complete_sources_and_no_shared_app_changes(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "verify_equivalent_build_base"))
		current = {
			"frappe": {"app.py": "native"},
			"deeplinkerp_branding": {"a.py": "old"},
			"china_finance": {"x.py": "finance"},
		}
		base = copy.deepcopy(current)
		base["deeplinkerp_branding"]["a.py"] = "older"
		overlay = {"a.py": "new"}
		manifest = {"china_finance": {"x.py": {"before": "finance", "after": "finance"}}}
		guard.verify_equivalent_build_base(current, base, overlay, manifest)
		for kind in ("native", "missing", "branding-extra", "shared-overlay"):
			changed = copy.deepcopy(base)
			changes = copy.deepcopy(manifest)
			if kind == "native":
				changed["frappe"]["app.py"] = "drift"
			elif kind == "missing":
				changed.pop("frappe")
			elif kind == "branding-extra":
				changed["deeplinkerp_branding"]["unknown.py"] = "extra"
			else:
				changes["china_finance"]["x.py"]["after"] = "new-finance"
			with self.subTest(kind=kind), self.assertRaises(AssertionError):
				guard.verify_equivalent_build_base(current, changed, overlay, changes)

	def test_crm_identity_freezes_full_tuple_tools_and_base_independently_of_branding(self):
		guard = self.module()
		manifest = {
			"scope": "crm-only",
			"base_image_id": "sha256:" + "0" * 64,
			"revisions": {
				app: char * 40
				for app, char in (
					("deeplinkerp_branding", "a"),
					("crm_integration", "b"),
					("china_finance", "c"),
					("oa_purchase_request", "d"),
				)
			},
			"release_tools_commit": "e" * 40,
			"release_tools": {"guard.py": "f" * 64},
		}
		identity = guard.immutable_release_identity(manifest)
		self.assertEqual(len(identity), 40)
		self.assertEqual(identity, guard.immutable_release_identity(copy.deepcopy(manifest)))
		for key in ("crm", "tools", "base"):
			changed = copy.deepcopy(manifest)
			if key == "crm":
				changed["revisions"]["crm_integration"] = "1" * 40
			elif key == "tools":
				changed["release_tools_commit"] = "2" * 40
			else:
				changed["base_image_id"] = "sha256:" + "3" * 64
			self.assertNotEqual(identity, guard.immutable_release_identity(changed))
		with self.assertRaises(AssertionError):
			guard.immutable_release_identity(dict(manifest, revisions={"crm_integration": "b" * 40}))

	def test_crm_source_approval_preserves_every_other_app_and_rejects_deletions(self):
		guard = self.module()
		before = {
			"deeplinkerp_branding": {"hooks.py": "a"},
			"crm_integration": {"api.py": "b", "keep.py": "c"},
			"client_akivision": {"x.py": "d"},
		}
		manifest = {
			"scope": "crm-only",
			"apps": {"crm_integration": {"api.py": {"before": "b", "after": "e"}}},
			"crm_sources_after": {"api.py": "e", "keep.py": "c"},
		}
		after = guard.approved_release_sources(before, before, before["deeplinkerp_branding"], manifest)
		self.assertEqual(after["crm_integration"], {"api.py": "e", "keep.py": "c"})
		self.assertEqual(after["client_akivision"], before["client_akivision"])
		for kind in ("baseline", "branding", "delete", "other-app", "omitted-deletion"):
			old, branding, contract = (
				copy.deepcopy(before),
				copy.deepcopy(before["deeplinkerp_branding"]),
				copy.deepcopy(manifest),
			)
			if kind == "baseline":
				old["client_akivision"]["x.py"] = "drift"
			elif kind == "branding":
				branding["hooks.py"] = "drift"
			elif kind == "delete":
				contract["apps"]["crm_integration"]["api.py"]["after"] = None
			elif kind == "omitted-deletion":
				contract["crm_sources_after"].pop("keep.py")
			else:
				contract["apps"]["client_akivision"] = {"x.py": {"before": "d", "after": "e"}}
			with self.subTest(kind=kind), self.assertRaises(AssertionError):
				guard.approved_release_sources(old, before, branding, contract)

	def test_runtime_generated_deltas_require_exact_frozen_hashes_and_never_hide_business_source(self):
		guard = self.module()
		base = {
			"deeplinkerp_branding": {
				"hooks.py": "business",
				"workspace_sidebar/deeplinkerp_settings.json": "image",
				"._hooks.py": "metadata",
			},
			"client_akivision": {"hooks.py": "preserved"},
		}
		runtime = copy.deepcopy(base)
		runtime["deeplinkerp_branding"]["workspace_sidebar/deeplinkerp_settings.json"] = "generated"
		runtime["deeplinkerp_branding"].pop("._hooks.py")
		deltas = {
			"deeplinkerp_branding": {
				"workspace_sidebar/deeplinkerp_settings.json": {"before": "image", "after": "generated"},
				"._hooks.py": {"before": "metadata", "after": None},
			}
		}
		guard.verify_runtime_source_delta(base, runtime, deltas)
		for kind in ("unlisted", "wrong-hash", "business", "missing-app"):
			current, approved = copy.deepcopy(runtime), copy.deepcopy(deltas)
			if kind == "unlisted":
				approved["deeplinkerp_branding"].pop("._hooks.py")
			elif kind == "wrong-hash":
				current["deeplinkerp_branding"]["workspace_sidebar/deeplinkerp_settings.json"] = "drift"
			elif kind == "missing-app":
				current.pop("client_akivision")
			else:
				current["deeplinkerp_branding"]["hooks.py"] = "drift"
				approved["deeplinkerp_branding"]["hooks.py"] = {"before": "business", "after": "drift"}
			with self.subTest(kind=kind), self.assertRaises(AssertionError):
				guard.verify_runtime_source_delta(base, current, approved)

	def test_shallower_base_allows_exact_crm_overlay_only_in_explicit_scope(self):
		guard = self.module()
		current = {
			"deeplinkerp_branding": {"a.py": "old"},
			"crm_integration": {"api.py": "crm"},
			"client_akivision": {"x.py": "native"},
		}
		base = copy.deepcopy(current)
		base["deeplinkerp_branding"]["a.py"] = "older"
		overlays = {"crm_integration": {"api.py": {"before": "crm", "after": "candidate"}}}
		guard.verify_equivalent_build_base(current, base, {"a.py": "old"}, overlays, scope="crm-only")
		base["client_akivision"]["x.py"] = "drift"
		with self.assertRaises(AssertionError):
			guard.verify_equivalent_build_base(current, base, {"a.py": "old"}, overlays, scope="crm-only")

	def module(self):
		path = ROOT / "deploy/production/joint_release_guards.py"
		self.assertTrue(path.exists(), "Durable joint release guards are missing")
		spec = importlib.util.spec_from_file_location("joint_release_guards", path)
		module = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(module)
		return module

	@contextlib.contextmanager
	def tenant_preflight_runtime(self, sites, *, crm_installed=True):
		guard = self.module()
		fields = self.metadata_module().CRM_FIELD_NAMES
		crm_definitions = [dt + "-" + name for dt, names in fields.items() for name in names]
		current = {
			"metadata": {
				"outside_rows": {
					"DocType": [{"name": "OperatingExpenseCompanyMap", "manual": "retained conflict"}]
				}
			},
			"audit": {"all_business_tables": "frozen", "all_app_sources": "frozen"},
		}

		def contract(**scope):
			return dict(
				scope,
				definitions=crm_definitions if scope.get("crm_only") else ["OperatingExpenseCompanyMap"],
			)

		def plan(before, contract, **kwargs):
			if not contract.get("crm_only") and not contract.get("native_only"):
				raise AssertionError("OperatingExpenseCompanyMap definition conflict")
			return {"new_definitions": contract["definitions"] if contract.get("crm_only") else []}

		metadata = types.SimpleNamespace(
			load_joint_contract=Mock(side_effect=contract),
			_capture_joint_state=Mock(side_effect=lambda **scope: copy.deepcopy(current)),
			_joint_plan=Mock(side_effect=plan),
			_read_only_native_planning=Mock(side_effect=contextlib.nullcontext),
			verify_current_joint_contract=Mock(),
		)
		installed = ["deeplinkerp_branding", "china_finance", "oa_purchase_request"] + (
			["crm_integration"] if crm_installed else []
		)
		frappe = types.SimpleNamespace(
			__version__="16.23.0",
			init=Mock(),
			connect=Mock(),
			destroy=Mock(),
			get_installed_apps=lambda: installed,
			db=types.SimpleNamespace(
				sql=Mock(return_value=[("11.8.6-MariaDB",)]),
				get_single_value=Mock(return_value=0),
				exists=Mock(return_value=True),
				rollback=Mock(),
				commit=Mock(side_effect=AssertionError("Preflight must not write")),
			),
		)
		with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
			root = Path(tmp)
			for site in sites:
				path = root / "sites" / site / "site_config.json"
				path.parent.mkdir(parents=True)
				path.write_text('{"maintenance_mode":0,"manual":"retained"}')
			stack.enter_context(
				patch.dict(
					sys.modules,
					{
						"frappe": frappe,
						"erpnext": types.SimpleNamespace(__version__="16.23.0"),
						"rq": types.SimpleNamespace(__version__="2.6.1"),
						"gunicorn": types.SimpleNamespace(__version__="23.0.0"),
						"procurement_release_metadata": metadata,
					},
				)
			)
			stack.enter_context(
				patch.object(
					guard,
					"Path",
					side_effect=lambda value: root if value == "/home/frappe/frappe-bench" else Path(value),
				)
			)
			stack.enter_context(patch.object(guard, "release_sites", return_value=sites))
			yield guard, metadata, current, frappe
			for site in sites:
				self.assertEqual(
					(root / "sites" / site / "site_config.json").read_text(),
					'{"maintenance_mode":0,"manual":"retained"}',
				)
			frappe.db.commit.assert_not_called()

	def test_crm_tenant_preflight_uses_bounded_planner_and_preserves_unrelated_conflict(self):
		for main_only in (True, False):
			with (
				self.subTest(main_only=main_only),
				self.tenant_preflight_runtime(("deeplinkerp.com",)) as (guard, metadata, current, frappe),
			):
				before = copy.deepcopy(current)
				with self.assertRaisesRegex(AssertionError, "OperatingExpenseCompanyMap definition conflict"):
					guard.tenant_preflight("16.23.0", main_only=main_only)
				result = guard.tenant_preflight("16.23.0", main_only=main_only, crm_only=True)
				metadata.load_joint_contract.assert_called_with(
					require_quiescent=False, native_only=False, crm_only=True
				)
				metadata._capture_joint_state.assert_called_with(native_only=False, crm_only=True)
				args, kwargs = metadata._joint_plan.call_args
				self.assertEqual(args[0], before)
				self.assertTrue(args[1]["crm_only"])
				self.assertEqual(
					kwargs, {"when": "preflight", "seed": "preflight", "require_quiescent": False}
				)
				entry = result["sites"]["deeplinkerp.com"]
				self.assertTrue(entry["crm_only"])
				self.assertFalse(entry["native_only"])
				self.assertEqual(len(entry["bounded_plan_definitions"]), 19)
				self.assertTrue(all("-custom_crm_" in name for name in entry["bounded_plan_definitions"]))
				self.assertEqual(entry["audit"], before)
				self.assertEqual(current, before)
				self.assertEqual(frappe.db.rollback.call_count, 2)
				self.assertEqual(frappe.destroy.call_count, 2)

	def test_crm_tenant_preflight_requires_installed_app_and_proven_main_site_scope(self):
		for sites, crm_installed, error in (
			(("deeplinkerp.com",), False, "actual CRM installation"),
			(self.module().SHARED_SITES, True, "CRM metadata is main-only"),
		):
			with (
				self.subTest(sites=sites, crm_installed=crm_installed),
				self.tenant_preflight_runtime(sites, crm_installed=crm_installed) as (
					guard,
					metadata,
					_,
					_frappe,
				),
			):
				with self.assertRaisesRegex(AssertionError, error):
					guard.tenant_preflight("16.23.0", crm_only=True)
				metadata.load_joint_contract.assert_not_called()
				metadata._capture_joint_state.assert_not_called()
				metadata._joint_plan.assert_not_called()
		with self.tenant_preflight_runtime(self.module().SHARED_SITES) as (guard, metadata, _, _frappe):
			metadata._joint_plan.side_effect = lambda *args, **kwargs: {"new_definitions": []}
			result = guard.tenant_preflight("16.23.0")
			self.assertEqual(set(result["sites"]), set(guard.SHARED_SITES))
			metadata.load_joint_contract.assert_has_calls(
				[
					call(require_quiescent=False, native_only=native, crm_only=False)
					for native in (False, True, True, True)
				]
			)
			self.assertEqual(
				[entry["native_only"] for entry in result["sites"].values()], [False, True, True, True]
			)

	def test_tenant_preflight_cli_propagates_explicit_crm_scope_and_legacy_default(self):
		guard = self.module()
		for flags in (("--crm-only",), ("--main-only", "--crm-only"), (), ("--main-only",)):
			with (
				self.subTest(flags=flags),
				patch.object(
					sys, "argv", ["guard", "--tenant-preflight", "--erpnext-version", "16.23.0", *flags]
				),
				patch.object(guard, "tenant_preflight", return_value={"sites": {}}) as preflight,
				contextlib.redirect_stdout(io.StringIO()),
			):
				guard.main()
				preflight.assert_called_once_with(
					"16.23.0", main_only="--main-only" in flags, crm_only="--crm-only" in flags
				)

	def schema(self):
		return {
			"columns": {"name": {"type": "varchar(140)", "default": "NULL"}},
			"indexes": {"PRIMARY": [{"column": "name", "unique": 1, "prefix": None}]},
			"table": {"engine": "InnoDB"},
		}

	def test_service_specific_exit_plan_does_not_signal_frontend_wrapper(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "service_exit_plan"), "Missing service-specific exit contract")
		self.assertEqual(
			guard.service_exit_plan("frontend", 8), {"signal": "TERM", "pid": 8, "exit_codes": [0]}
		)
		self.assertEqual(
			guard.service_exit_plan("scheduler"), {"signal": "INT", "pid": 1, "exit_codes": [0, 1]}
		)
		self.assertEqual(
			guard.service_exit_plan("websocket"),
			{"signal": "KILL", "pid": 1, "exit_codes": [137], "requires_idle_relay": True},
		)
		for service, pid in (("frontend", 1), ("frontend", 0), ("database", None)):
			with self.subTest(service=service, pid=pid), self.assertRaises(AssertionError):
				guard.service_exit_plan(service, pid)

	def test_native_relay_entrypoint_rejects_preloads_alternate_programs_and_app_mounts(self):
		guard = self.module()
		argv = ["node", "/home/frappe/frappe-bench/apps/frappe/socketio.js"]
		guard.validate_native_relay_process(argv, [], [])
		for arguments, environment, mounts in (
			(["node", "/tmp/other.js"], [], []),
			(argv, ["NODE_OPTIONS=--require=/tmp/other.js"], []),
			(argv, [], [{"Destination": "/home/frappe/frappe-bench/apps/frappe"}]),
			(argv, [], [{"Destination": "/home/frappe/frappe-bench"}]),
		):
			with (
				self.subTest(arguments=arguments, environment=environment, mounts=mounts),
				self.assertRaises(AssertionError),
			):
				guard.validate_native_relay_process(arguments, environment, mounts)

	def test_failed_native_command_keeps_private_diagnostics_without_public_error_text(self):
		guard = self.module()
		with (
			tempfile.TemporaryDirectory() as directory,
			patch.dict(os.environ, {"DEEPLINKERP_COMMAND_ERROR_DIR": directory}),
			patch.object(
				guard.subprocess,
				"run",
				side_effect=guard.subprocess.CalledProcessError(
					1, ["docker"], output="private stdout", stderr="private stderr"
				),
			),
		):
			with self.assertRaises(RuntimeError) as error:
				guard._host_call(["docker", "probe"])
			self.assertNotIn("private stderr", str(error.exception))
			files = list(Path(directory).iterdir())
			self.assertEqual(len(files), 1)
			self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
			self.assertEqual(json.loads(files[0].read_bytes())["stderr"], "private stderr")

	def test_idle_relay_requires_all_business_services_stopped_and_no_clients_or_db_work(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "assert_idle_relay"), "Missing stateless relay barrier")
		proof = {
			"native": True,
			"containers": {
				role: {"running": False} for role in guard.RELEASE_SERVICES if role != "websocket"
			},
			"database": {"sessions": [], "transactions": []},
			"relay": {"client_connections": [], "unreviewed_connections": []},
		}
		guard.assert_idle_relay(proof)
		for bad in ("native", "container", "session", "transaction", "client", "connection"):
			with self.subTest(bad=bad):
				changed = copy.deepcopy(proof)
				if bad == "native":
					changed["native"] = False
				elif bad == "container":
					changed["containers"]["backend"]["running"] = True
				elif bad in {"session", "transaction"}:
					changed["database"][bad + "s"] = ["active"]
				else:
					changed["relay"][
						"client_connections" if bad == "client" else "unreviewed_connections"
					] = ["active"]
				with self.assertRaises(AssertionError):
					guard.assert_idle_relay(changed)

	def test_relay_socket_parser_classifies_owned_sockets_not_other_container_connections(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "classify_relay_sockets"), "Missing owned socket inventory")
		rows = [
			"0: 00000000:2328 00000000:0000 0A 0 0 0 0 0 11",
			"1: 0100007F:ABCD 0100007F:18EB 01 0 0 0 0 0 12",
			"2: 0100007F:2328 0100007F:AA00 01 0 0 0 0 0 13",
		]
		self.assertEqual(
			guard.classify_relay_sockets(rows, {"11", "12"}),
			{"client_connections": [], "unreviewed_connections": []},
		)
		self.assertEqual(len(guard.classify_relay_sockets(rows, {"13"})["client_connections"]), 1)
		with self.assertRaises(AssertionError):
			guard.classify_relay_sockets(["malformed"], {"11"})

	def test_service_exit_receipt_rejects_cold_worker_or_unproved_relay(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "validate_service_exit_receipt"), "Missing exit receipt validation")
		plans = {
			role: guard.service_exit_plan(role, 8 if role == "frontend" else None)
			for role in guard.RELEASE_SERVICES
		}
		state = {
			"contract": {"exit_protocol": 2, "exit_plan": plans},
			"before": {
				"native": {"native_source_sha256": guard.NATIVE_RELAY_SOURCES},
				"source_host": {"MainPID": "0"},
				"containers": {role: {"id": role} for role in plans},
			},
			"after": {
				"containers": {
					role: {"id": role, "running": False, "exit_code": plan["exit_codes"][0]}
					for role, plan in plans.items()
				},
				"relay_idle_proof": {
					"native": True,
					"containers": {role: {"running": False} for role in plans if role != "websocket"},
					"database": {"sessions": [], "transactions": []},
					"relay": {"client_connections": [], "unreviewed_connections": []},
				},
				"database": {"sessions": [], "transactions": []},
			},
		}
		guard.validate_service_exit_receipt(state)
		for bad in ("worker", "relay", "database", "identity", "native"):
			with self.subTest(bad=bad):
				changed = copy.deepcopy(state)
				if bad == "worker":
					changed["after"]["containers"]["queue-long"]["exit_code"] = 137
				elif bad == "relay":
					changed["after"].pop("relay_idle_proof")
				elif bad == "database":
					changed["after"]["database"]["transactions"] = ["active"]
				elif bad == "identity":
					changed["after"]["containers"]["websocket"]["id"] = "other"
				else:
					changed["before"]["native"]["native_source_sha256"] = {}
				with self.assertRaises((AssertionError, KeyError)):
					guard.validate_service_exit_receipt(changed)

	def test_source_failure_is_preserved_but_not_confused_with_active_work(self):
		guard = self.module()
		with tempfile.TemporaryDirectory() as directory:
			Path(directory, "run.json").write_text(json.dumps({"active": None, "last": {"status": "Failed"}}))
			status = "MainPID=0\nActiveState=failed\nResult=exit-code\nExecMainCode=1\nExecMainStatus=1\n"
			with patch.object(guard, "_host_call", return_value=status):
				proof = guard.source_host_proof(root=Path(directory))
				self.assertEqual(proof["Result"], "exit-code")
				self.assertEqual(proof["run.json"]["last"]["status"], "Failed")
				Path(directory, "run.json").write_text(json.dumps({"active": "unfinished"}))
				with self.assertRaises(AssertionError):
					guard.source_host_proof(root=Path(directory))
			with patch.object(guard, "_host_call", return_value=status.replace("MainPID=0", "MainPID=15")):
				with self.assertRaises(AssertionError):
					guard.source_host_proof(root=Path(directory))

	def test_drain_reaches_relay_only_after_business_exits_and_stops_on_active_database(self):
		for active_database, restart_policy in (
			(False, "unless-stopped"),
			(True, "unless-stopped"),
			(False, "no"),
			(True, "no"),
		):
			with (
				self.subTest(active_database=active_database, restart_policy=restart_policy),
				tempfile.TemporaryDirectory() as directory,
			):
				guard = self.module()
				states = {
					role: {
						"Id": role,
						"Image": "image",
						"State": {
							"Running": True,
							"StartedAt": "start",
							"Pid": 1,
							"ExitCode": 0,
							"OOMKilled": False,
						},
						"Config": {"Hostname": role, "Env": []},
						"HostConfig": {"RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}},
					}
					for role in guard.RELEASE_SERVICES
				}
				states["frontend"]["HostConfig"]["RestartPolicy"]["Name"] = restart_policy
				argv = {
					"backend": [
						"gunicorn",
						"--workers",
						"2",
						"--threads",
						"4",
						"--worker-class",
						"gthread",
						"--timeout",
						"120",
						"--preload",
						"frappe.app:application",
					],
					"queue-long": ["bench", "worker"],
					"queue-short": ["bench", "worker"],
					"scheduler": ["bench", "schedule"],
					"websocket": ["node", "/home/frappe/frappe-bench/apps/frappe/socketio.js"],
				}
				processes = {
					role: {"1": {"pid": 1, "start": "1", "parent": 0, "argv": values}}
					for role, values in argv.items()
				}
				for pid in (8, 9):
					processes["backend"][str(pid)] = {"pid": pid, "parent": 1, "argv": ["gunicorn"]}
				rq = {
					"queues": {"bench:short": [], "bench:long": []},
					"intermediate": {},
					"registries": {},
					"jobs": {},
					"executions": {},
					"workers": {},
					"tombstones": {},
					"worker_sets": {},
				}
				for role in ("queue-short", "queue-long"):
					rq["workers"]["rq:worker:" + role] = {"hostname": role, "pid": "1", "birth": "then"}
				stopped = copy.deepcopy(rq)
				stopped["workers"] = {}
				signals = []

				def host(command, **kwargs):
					if command[:2] == ["docker", "update"]:
						self.assertEqual(command, ["docker", "update", "--restart", "no", "frontend"])
						states["frontend"]["HostConfig"]["RestartPolicy"] = {
							"Name": "no",
							"MaximumRetryCount": 0,
						}
						return "frontend"
					if command[:2] == ["docker", "logs"]:
						return "warm shutdown\nWorker exiting 8\nWorker exiting 9\n"
					if command[:2] == ["docker", "inspect"]:
						return json.dumps([states[role] for role in command[2:]])
					if "--version" in command:
						return "v24.12.0\n"
					role = "frontend" if command[:2] == ["docker", "exec"] else command[-1]
					if role == "frontend" and states[role]["HostConfig"]["RestartPolicy"]["Name"] != "no":
						states[role]["State"]["StartedAt"] = "restarted"
						return role
					if role == "websocket":
						self.assertTrue(
							all(
								not states[item]["State"]["Running"]
								for item in guard.RELEASE_SERVICES
								if item != role
							)
						)
					signals.append((role, command))
					states[role]["State"].update(Running=False, ExitCode=137 if role == "websocket" else 0)
					return role

				def read(role, tool, action):
					if action == "--rq-drain-snapshot":
						return copy.deepcopy(rq)
					if action == "--runtime-proof":
						return {"native_source_sha256": guard.NATIVE_RELAY_SOURCES}
					if action == "--relay-connections":
						return {"client_connections": [], "unreviewed_connections": []}
					return processes[role]

				log = types.SimpleNamespace(
					stdout="warm shutdown\nWorker exiting 8\nWorker exiting 9\n", stderr=""
				)
				with (
					patch.object(
						guard, "_container_inspect", side_effect=lambda role: copy.deepcopy(states[role])
					),
					patch.object(guard, "_container_read", side_effect=read),
					patch.object(guard, "frontend_master", return_value={"pid": 12}),
					patch.object(guard, "source_host_proof", return_value={"MainPID": "0"}),
					patch.object(guard, "_command_rq_snapshot", return_value=stopped),
					patch.object(
						guard,
						"database_idle_snapshot",
						return_value={"sessions": ["active"] if active_database else [], "transactions": []},
					),
					patch.object(guard, "_host_call", side_effect=host),
					patch.object(guard.subprocess, "run", return_value=log),
				):
					if active_database:
						with self.assertRaisesRegex(AssertionError, "database activity"):
							guard.drain_release(Path(directory) / "drain.json", "tool", "a" * 40)
					else:
						self.assertTrue(
							guard.drain_release(Path(directory) / "drain.json", "tool", "a" * 40)["quiescent"]
						)
				self.assertEqual(
					[role for role, _ in signals],
					["frontend", "scheduler", "queue-long", "queue-short", "backend"]
					+ ([] if active_database else ["websocket"]),
				)
				self.assertNotIn("KILL", str([command for role, command in signals if role != "websocket"]))
				receipt = json.loads(Path(directory, "drain.json").read_bytes())
				self.assertEqual(receipt["before"]["frontend_restart_policy"]["Name"], restart_policy)
				self.assertEqual(receipt["steps"][0]["status"], "complete")

	def test_native_delta_keeps_every_original_column_index_and_table_option(self):
		guard = self.module().assert_schema_delta
		before = self.schema()
		addition = {
			"columns": {"custom_operating_event_key": {"type": "varchar(140)", "default": "NULL"}},
			"indexes": {
				"custom_operating_event_key": [
					{"column": "custom_operating_event_key", "unique": 1, "prefix": None}
				]
			},
		}
		after = copy.deepcopy(before)
		for kind, entries in addition.items():
			after[kind].update(entries)
		guard(before, after, addition)
		for scenario in ("column", "index", "extra", "definition", "table"):
			with self.subTest(scenario=scenario):
				changed = copy.deepcopy(after)
				if scenario == "column":
					changed["columns"]["name"]["default"] = "''"
				elif scenario == "index":
					changed["indexes"]["PRIMARY"][0]["prefix"] = 10
				elif scenario == "extra":
					changed["columns"]["unapproved"] = {}
				elif scenario == "definition":
					changed["indexes"]["custom_operating_event_key"][0]["unique"] = 0
				else:
					changed["table"]["engine"] = "MyISAM"
				with self.assertRaises(AssertionError):
					guard(before, changed, addition)

	def test_unique_event_index_must_be_full_length_single_column_and_unique(self):
		guard = self.module().validate_event_index
		row = {"column": "custom_operating_event_key", "unique": 1, "prefix": None, "type": "BTREE"}
		guard([row])
		for rows in (
			[dict(row, prefix=40)],
			[dict(row, unique=0)],
			[row, dict(row, column="name")],
			[dict(row, column="custom_operating_source")],
		):
			with self.subTest(rows=rows), self.assertRaises(AssertionError):
				guard(rows)

	def test_semantic_metadata_comparison_preserves_all_native_behavior_flags(self):
		semantic = self.module().semantic_row
		row = {
			"name": "generated",
			"creation": "then",
			"modified": "then",
			"owner": "Administrator",
			"modified_by": "Administrator",
			"fieldname": "custom_operating_source",
			"reqd": 0,
			"default": None,
			"hidden": 0,
			"read_only": 1,
			"no_copy": 1,
			"unique": 0,
			"permlevel": 0,
			"options": "Operating Expense Source",
			"idx": 0,
		}
		self.assertEqual(semantic(row), semantic(dict(row, name="other", modified="now")))
		for field in (
			"reqd",
			"default",
			"hidden",
			"read_only",
			"no_copy",
			"unique",
			"permlevel",
			"options",
			"idx",
		):
			with self.subTest(field=field):
				self.assertNotEqual(semantic(row), semantic(dict(row, **{field: "changed"})))

	def metadata_module(self):
		guard_module = patch.dict(sys.modules, {"joint_release_guards": self.module()})
		guard_module.start()
		self.addCleanup(guard_module.stop)
		path = ROOT / "deploy/production/procurement_release_metadata.py"
		sys.path.insert(0, str(path.parent))
		try:
			spec = importlib.util.spec_from_file_location("metadata", path)
			module = importlib.util.module_from_spec(spec)
			spec.loader.exec_module(module)
			return module
		finally:
			sys.path.pop(0)

	def test_crm_definition_capture_executes_only_frozen_definition_builders(self):
		module = self.metadata_module()
		source = """import frappe
PROCESS_STATUS_OPTIONS = "pending"
def execute():
    raise AssertionError("installer must never execute")
def audit_fields(definitions, insert_after):
    return [dict(fieldname=name, fieldtype=kind, insert_after=insert_after) for name, kind in definitions]
def create_crm_custom_fields():
    create_custom_fields({"Sales Order Item": audit_fields([("custom_crm_order_item_id", "Data")], "item_code"), "Item": [dict(fieldname="legacy", fieldtype="Data")]}, update=True)
"""
		definitions = module._capture_crm_definitions(source)
		self.assertEqual(definitions["Sales Order Item"][0]["fieldname"], "custom_crm_order_item_id")
		self.assertEqual(definitions["Item"][0]["fieldname"], "legacy")
		with self.assertRaises((AssertionError, NameError)):
			module._capture_crm_definitions(
				source.replace(
					"create_custom_fields({", 'frappe.db.sql("delete forbidden"); create_custom_fields({'
				)
			)

	def test_crm_schema_delta_is_additive_defaults_only_and_strict_native_ddl(self):
		module = self.metadata_module()
		fields = {
			"custom_crm_order_item_id": {
				"fieldname": "custom_crm_order_item_id",
				"fieldtype": "Data",
				"length": 140,
			},
			"custom_crm_historical_replay": {
				"fieldname": "custom_crm_historical_replay",
				"fieldtype": "Check",
			},
		}
		before = {"schema": self.schema()}
		additions = module._crm_schema_additions(before, fields)
		self.assertEqual(set(additions["columns"]), set(fields))
		self.assertEqual(additions["columns"]["custom_crm_historical_replay"]["default_value"], "0")
		module._validate_crm_ddl(
			"ALTER TABLE `tabDelivery Note` ADD COLUMN `custom_crm_order_item_id` varchar(140)",
			"Delivery Note",
			{"custom_crm_order_item_id"},
			fields,
		)
		module._validate_crm_ddl(
			"ALTER TABLE `tabDelivery Note Item` ADD COLUMN `custom_crm_source_unit_price` decimal(21,9) NOT NULL DEFAULT 0.0",
			"Delivery Note Item",
			{"custom_crm_source_unit_price"},
			{"custom_crm_source_unit_price": {"fieldtype": "Float"}},
		)
		for query in (
			"ALTER TABLE `tabDelivery Note` DROP COLUMN `name`",
			"ALTER TABLE `tabSales Order` ADD COLUMN `custom_crm_order_item_id` varchar(140)",
			"ALTER TABLE `tabDelivery Note` ADD COLUMN `custom_crm_order_item_id` varchar(90)",
		):
			with self.subTest(query=query), self.assertRaises(AssertionError):
				module._validate_crm_ddl(query, "Delivery Note", set(fields), fields)

	def test_crm_stock_type_keeps_existing_raw_rows_and_refuses_purpose_conflict(self):
		module = self.metadata_module()
		row = {
			"name": "CRM Outbound Temporary Receipt",
			"purpose": "Material Receipt",
			"creation": "old",
			"is_standard": 1,
			"owner": "manual-owner",
		}
		wanted = dict(row, creation="new", is_standard=0, owner="Administrator")
		self.assertEqual(module._crm_stock_type_plan([row], wanted), [row])
		self.assertEqual(module._crm_stock_type_plan([], wanted), [wanted])
		with self.assertRaises(AssertionError):
			module._crm_stock_type_plan([dict(row, purpose="Material Transfer")], wanted)

	def test_existing_page_compatibility_is_only_null_or_exact_name_and_never_rewrites_raw_rows(self):
		module = self.metadata_module()
		definition = {
			"source": {"doctype": "Page", "name": "operating-expenses"},
			"native": {"Page": [{"page_name": None, "title": "运营费用", "idx": 0}]},
		}
		for route in (None, "operating-expenses", "other-page"):
			row = {
				"name": "operating-expenses",
				"page_name": route,
				"title": "运营费用",
				"idx": 0,
				"creation": "before",
				"modified": "before",
			}
			scope = {"Page": [row], "Has Role": []}
			before = copy.deepcopy(scope)
			if route == "other-page":
				with self.assertRaises(AssertionError):
					module._definition_matches(scope, "operating-expenses", definition)
			else:
				self.assertTrue(module._definition_matches(scope, "operating-expenses", definition))
			self.assertEqual(scope, before)

	def page_title_fixture(self, module, *, route=None, title="运营费用"):
		page = {
			"name": "operating-expenses",
			"page_name": route,
			"title": title,
			"module": "Deeplinkerp Branding",
			"standard": "Yes",
			"idx": 0,
			"creation": "original",
			"modified": "original",
			"owner": "original-user",
			"modified_by": "original-user",
		}
		role = {
			"name": "original-role-id",
			"parent": page["name"],
			"parenttype": "Page",
			"parentfield": "roles",
			"role": "System Manager",
			"idx": 1,
			"creation": "original",
			"modified": "original",
		}
		before = {
			"metadata": {"scope": {"Page": [page], "Has Role": [role], "Custom Field": []}},
			"models": {},
			"operating_singles": [],
			"je": {"schema": {"columns": {}, "indexes": {}}},
		}
		definition = {
			"source": {"doctype": "Page", "name": page["name"], "title": "运营支出"},
			"native": {
				"Page": [self.module().semantic_row(dict(page, page_name=None, title="运营支出"))],
				"Has Role": [self.module().semantic_row(role)],
			},
		}
		contract = {
			"definitions": {page["name"]: definition},
			"custom_fields": {},
			"native_metadata_schemas": {"DocField": {"columns": {}}},
		}
		return before, contract

	def page_title_plan(self, module, before, contract, **kwargs):
		fake = types.SimpleNamespace(
			db=types.SimpleNamespace(sql=lambda *a, **kw: [], exists=lambda *a: True),
			get_meta=lambda *a, **kw: types.SimpleNamespace(fields=[]),
		)
		with (
			patch.dict(
				sys.modules,
				{
					"frappe": fake,
					"frappe.model.meta": types.SimpleNamespace(Meta=object),
					"audit_unified_purchase": types.SimpleNamespace(table_schema=lambda *a: None),
				},
			),
			patch.object(module, "_desired_navigation", lambda scope, **kw: scope),
			patch.object(module, "_native_schema_sql", lambda *a: []),
		):
			return module._joint_plan(before, contract, when="frozen-now", seed="frozen", **kwargs)

	def test_joint_plan_records_only_approved_operating_title_upgrade_and_preserves_raw_parent_children(self):
		module = self.metadata_module()
		for route in (None, "operating-expenses"):
			with self.subTest(route=route):
				before, contract = self.page_title_fixture(module, route=route)
				original, frozen = copy.deepcopy(before), copy.deepcopy(contract)
				with self.assertRaisesRegex(AssertionError, "Conflicting full native definition"):
					module._definition_matches(
						before["metadata"]["scope"],
						"operating-expenses",
						contract["definitions"]["operating-expenses"],
					)
				plan = self.page_title_plan(module, before, contract)
				wanted = copy.deepcopy(before["metadata"]["scope"])
				wanted["Page"][0]["title"] = "运营支出"
				self.assertEqual(plan["scope"], wanted)
				self.assertEqual(plan["new_definitions"], [])
				self.assertEqual(
					plan["page_title_updates"],
					[
						{
							"name": "operating-expenses",
							"field": "title",
							"before": "运营费用",
							"after": "运营支出",
						}
					],
				)
				self.assertEqual(before, original)
				self.assertEqual(contract, frozen)

	def test_title_upgrade_rejects_other_titles_routes_parent_fields_children_and_pages(self):
		module = self.metadata_module()
		for conflict in (
			"other-title",
			"wrong-route",
			"module",
			"standard",
			"extra-parent-field",
			"role",
			"child-parentfield",
			"child-idx",
			"extra-child",
			"other-page",
			"wrong-source-title",
		):
			with self.subTest(conflict=conflict):
				before, contract = self.page_title_fixture(module)
				page, role = (
					before["metadata"]["scope"]["Page"][0],
					before["metadata"]["scope"]["Has Role"][0],
				)
				if conflict == "other-title":
					page["title"] = "自定义标题"
				elif conflict == "wrong-route":
					page["page_name"] = "other-page"
				elif conflict in {"module", "standard"}:
					page[conflict] = "unapproved"
				elif conflict == "extra-parent-field":
					page["show_title"] = 1
				elif conflict in {"role", "child-parentfield", "child-idx"}:
					role[
						{"role": "role", "child-parentfield": "parentfield", "child-idx": "idx"}[conflict]
					] = "unapproved"
				elif conflict == "extra-child":
					before["metadata"]["scope"]["Has Role"].append(dict(role, name="extra", idx=2))
				elif conflict == "wrong-source-title":
					contract["definitions"]["operating-expenses"]["source"]["title"] = "其他新标题"
					contract["definitions"]["operating-expenses"]["native"]["Page"][0]["title"] = "其他新标题"
				else:
					page["name"] = role["parent"] = "purchase-payables"
					definition = contract["definitions"].pop("operating-expenses")
					definition["source"]["name"] = "purchase-payables"
					definition["native"]["Has Role"][0]["parent"] = "purchase-payables"
					contract["definitions"]["purchase-payables"] = definition
				original = copy.deepcopy(before)
				with self.assertRaises(AssertionError):
					self.page_title_plan(module, before, contract)
				self.assertEqual(before, original)

	def test_exact_new_title_is_noop_and_never_records_an_upgrade(self):
		module = self.metadata_module()
		before, contract = self.page_title_fixture(module, route="operating-expenses", title="运营支出")
		plan = self.page_title_plan(module, before, contract)
		self.assertEqual(plan["scope"], before["metadata"]["scope"])
		self.assertEqual(plan["new_definitions"], [])
		self.assertEqual(plan.get("page_title_updates"), [])

	def test_existing_exact_scheduled_method_keeps_native_generated_row_identity(self):
		module = self.metadata_module()
		row = {
			"name": "native-hash-id",
			"method": module.OPERATING_METHOD,
			"frequency": "Cron",
			"cron_format": "*/15 * * * *",
			"stopped": 0,
			"creation": "original",
		}
		definition = {
			"source": {
				"doctype": "Scheduled Job Type",
				"name": module.OPERATING_METHOD,
				"method": module.OPERATING_METHOD,
			},
			"native": {"Scheduled Job Type": [self.module().semantic_row(row)]},
		}
		scope = {"Scheduled Job Type": [row]}
		self.assertTrue(module._definition_matches(scope, module.OPERATING_METHOD, definition))
		self.assertEqual(scope["Scheduled Job Type"][0]["name"], "native-hash-id")

	def navigation_fixture(self):
		from tests.test_procurement_navigation import Doc, Row, navigation

		class NativeRow(Row):
			def _fix_numeric_types(self):
				for key in ("docstatus", "idx", "child"):
					self[key] = int(self.get(key) or 0)

			def get_valid_dict(self, **kwargs):
				return {
					key: value for key, value in self.items() if key not in {"doctype", "display_depends_on"}
				}

		class NativeSidebar(Doc):
			@property
			def meta(self):
				return types.SimpleNamespace(
					get_table_fields=lambda: [
						types.SimpleNamespace(fieldname="items", options="Workspace Sidebar Item")
					]
				)

			def as_dict(self):
				return copy.deepcopy(dict(self))

			def get_all_children(self):
				return self["items"]

			def get_valid_dict(self, **kwargs):
				return {key: value for key, value in self.items() if key not in {"doctype", "items"}}

			def append(self, table, values):
				row = NativeRow(
					values,
					doctype="Workspace Sidebar Item",
					name=None,
					docstatus="0",
					idx="0",
					child="0",
					parent="Accounting",
					parenttype="Workspace Sidebar",
					parentfield=table,
				)
				self[table].append(row)
				return row

		original = NativeRow(
			doctype="Workspace Sidebar Item",
			name="custom-original",
			docstatus=0,
			idx=1,
			child=0,
			parent="Accounting",
			parenttype="Workspace Sidebar",
			parentfield="items",
			label="原有入口",
			link_to="Journal Entry",
			link_type="DocType",
			filters='{"keep":"原始字节"}',
			display_depends_on="eval:doc.keep_custom",
			creation="original",
			modified="original",
		)
		doc = NativeSidebar(
			doctype="Workspace Sidebar",
			name="Accounting",
			creation="original",
			modified="original",
			items=[original],
		)
		scope = {
			"Workspace": [],
			"Workspace Sidebar": [doc.get_valid_dict()],
			"Workspace Sidebar Item": [{key: value for key, value in original.items() if key != "doctype"}],
		}
		fake = types.SimpleNamespace(get_doc=lambda *args: doc)
		operating = types.SimpleNamespace(
			ENTRIES=(("运营费用", "Page", "operating-expenses", "receipt-text"),),
			TARGETS={"operating-expenses"},
			_anchor=lambda doc, table: len(doc.get(table) or []),
		)
		columns = {
			key: {"nullable": "YES", "type": "varchar(140)", "default_value": "NULL"}
			for key in scope["Workspace Sidebar Item"][0]
		}
		for key in ("docstatus", "idx", "child"):
			columns[key].update(nullable="NO", type="int(11)", default_value="0")
		return scope, fake, operating, navigation, columns

	def test_new_navigation_rows_pad_legacy_sql_columns_coerce_native_types_and_preserve_existing_bytes(self):
		module = self.metadata_module()
		scope, fake, operating, navigation, columns = self.navigation_fixture()
		before = copy.deepcopy(scope)
		audit = types.SimpleNamespace(table_schema=lambda doctype: {"columns": columns})
		with patch.dict(
			sys.modules,
			{
				"frappe": fake,
				"frappe.utils": types.SimpleNamespace(cint=lambda value: int(value or 0)),
				"audit_unified_purchase": audit,
				"deeplinkerp_branding.procurement_navigation": navigation,
				"deeplinkerp_branding.operating_navigation": operating,
			},
		):
			planned = module._desired_navigation(scope, when="2026-10-06 00:00:00.000000", seed="frozen")
		old, new = sorted(planned["Workspace Sidebar Item"], key=lambda row: row["idx"])
		self.assertEqual(old, before["Workspace Sidebar Item"][0])
		self.assertIn("display_depends_on", new)
		self.assertIsNone(new["display_depends_on"])
		for key in ("docstatus", "idx", "child"):
			self.assertIs(type(new[key]), int)
		self.assertEqual(scope, before)

	def test_new_navigation_rows_reject_unknown_nonnull_physical_defaults_before_writes(self):
		module = self.metadata_module()
		scope, fake, operating, navigation, columns = self.navigation_fixture()
		columns["display_depends_on"].update(nullable="NO", default_value=None)
		before = copy.deepcopy(scope)
		audit = types.SimpleNamespace(table_schema=lambda doctype: {"columns": columns})
		with patch.dict(
			sys.modules,
			{
				"frappe": fake,
				"frappe.utils": types.SimpleNamespace(cint=lambda value: int(value or 0)),
				"audit_unified_purchase": audit,
				"deeplinkerp_branding.procurement_navigation": navigation,
				"deeplinkerp_branding.operating_navigation": operating,
			},
		):
			with self.assertRaisesRegex(
				AssertionError, "Unknown non-NULL native metadata default: display_depends_on"
			):
				module._desired_navigation(scope, when="2026-10-06 00:00:00.000000", seed="frozen")
		self.assertEqual(scope, before)

	def test_receipt_is_private_and_preserves_first_baseline_after_identical_apply(self):
		module = self.module()
		identity = {"candidate_sha": "a" * 40, "contract_sha256": "b" * 64}
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			receipt = module.DDLReceipt.create(path, identity, {"je": "original"}, {"frozen": True})
			self.assertEqual(path.stat().st_mode & 0o777, 0o600)
			with self.assertRaises(FileExistsError):
				module.DDLReceipt.create(path, identity, {"je": "different"}, {})
			receipt.plan("add-column", {"absent": True}, {"nullable": True})
			pending = module.DDLReceipt.load(path, identity)
			self.assertEqual(pending.state["steps"][0]["status"], "pending")
			receipt.complete("add-column", {"nullable": True})
			receipt.finish({"je": "original", "col": None})
			first = path.read_bytes()
			module.DDLReceipt.load(path, identity).finish({"je": "original", "col": None})
			self.assertEqual(path.read_bytes(), first)
			self.assertEqual(json.loads(first)["before"], {"je": "original"})
			self.assertEqual(
				json.loads(first)["before_sha256"],
				hashlib.sha256(module.serialized({"je": "original"})).hexdigest(),
			)

	def test_receipt_refuses_identity_baseline_or_actual_result_drift(self):
		module = self.module()
		identity = {"candidate_sha": "a" * 40, "contract_sha256": "b" * 64}
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			receipt = module.DDLReceipt.create(path, identity, {}, {})
			receipt.plan("index", [], [{"unique": 1}])
			with self.assertRaises(AssertionError):
				receipt.complete("index", [{"unique": 0}])
			with self.assertRaises(AssertionError):
				module.DDLReceipt.load(path, dict(identity, candidate_sha="c" * 40))
			state = json.loads(path.read_bytes())
			state["before"] = {"tampered": True}
			path.write_text(json.dumps(state))
			with self.assertRaises(AssertionError):
				module.DDLReceipt.load(path, identity)

	def test_each_pending_intent_fsyncs_file_then_rename_then_directory_before_returning(self):
		module = self.module()
		identity = {"candidate_sha": "a" * 40, "contract_sha256": "b" * 64}
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			receipt = module.DDLReceipt.create(path, identity, {}, {})
			events = []
			original_fsync, original_replace = os.fsync, os.replace

			def fsync(fd):
				events.append("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
				return original_fsync(fd)

			def replace(source, target):
				events.append("rename")
				return original_replace(source, target)

			with patch.object(module.os, "fsync", fsync), patch.object(module.os, "replace", replace):
				for number in range(9):
					events.clear()
					receipt.plan("ddl-" + str(number), {"before": number}, {"after": number})
					self.assertEqual(events, ["file", "rename", "directory"])
					self.assertEqual(json.loads(path.read_bytes())["steps"][-1]["status"], "pending")
					self.assertEqual(path.stat().st_mode & 0o777, 0o600)

	def test_installer_extends_existing_cli_and_does_not_run_broad_migration_hooks(self):
		source = (ROOT / "deploy/production/procurement_release_metadata.py").read_text()
		self.assertIn("def apply_joint_metadata(", source)
		self.assertIn("def restore_joint_metadata(", source)
		self.assertIn('"--joint-apply"', source)
		self.assertNotIn("sync_jobs(", source)
		self.assertNotIn("clear_events(", source)
		self.assertNotIn("after_migrate(", source)

	def test_frozen_receipt_contract_hashes_the_complete_installer_modules(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "_installer_source_files"))
		files = module._installer_source_files()
		self.assertEqual(
			set(files),
			{"procurement_release_metadata.py", "audit_unified_purchase.py", "joint_release_guards.py"},
		)
		for name, digest in files.items():
			self.assertEqual(
				digest, hashlib.sha256((ROOT / "deploy/production" / name).read_bytes()).hexdigest()
			)

	def rollback_fixture(self, module, path):
		before = {
			"je": {"original_columns": ["name"], "rows": [{"name": "original-je"}], "schema": self.schema()},
			"models": {"Operating Expense Source": {"schema": None, "rows": []}},
			"metadata": {"scope": {"Scheduled Job Type": []}},
			"audit": {
				"release_sources_all": {"branding": "old"},
				"preserved_apps": {"china_finance": "finance", "crm_integration": "crm"},
			},
		}
		after = copy.deepcopy(before)
		after["audit"]["release_sources_all"] = {"branding": "candidate"}
		after["je"]["schema"]["columns"]["custom_operating_event_key"] = {
			"type": "varchar(140)",
			"default": "NULL",
		}
		after["je"]["schema"]["indexes"]["custom_operating_event_key"] = [
			{"column": "custom_operating_event_key", "unique": 1, "prefix": None}
		]
		after["models"]["Operating Expense Source"]["schema"] = self.schema()
		after["metadata"]["scope"]["Scheduled Job Type"] = [
			{"name": "exact-new-job", "method": module.OPERATING_METHOD, "creation": "frozen"}
		]
		contract = {
			"metadata_plan": {
				"scope": after["metadata"]["scope"],
				"new_definitions": ["Operating Expense Source"],
			},
			"sources_before": before["audit"]["release_sources_all"],
			"sources_after": after["audit"]["release_sources_all"],
			"preserved_before": before["audit"]["preserved_apps"],
		}
		contract.update(
			model_schemas={name: model["schema"] for name, model in after["models"].items()},
			custom_fields=dict.fromkeys(module.CUSTOM_FIELD_ORDER),
		)
		receipt = self.module().DDLReceipt.create(
			path, {"candidate_sha": "a" * 40, "contract_sha256": "b" * 64}, before, contract
		)
		receipt.finish(after)
		return receipt, before, after

	def mocked_rollback(self, module, path, current, events, **kwargs):
		def ddl(query):
			events.append(query)
			if query.startswith("DROP TABLE"):
				current["models"]["Operating Expense Source"]["schema"] = None
			else:
				current["je"]["schema"]["columns"].pop("custom_operating_event_key", None)
				current["je"]["schema"]["indexes"].pop("custom_operating_event_key", None)

		def write_scope(old, new):
			events.append("metadata-write")
			current["metadata"]["scope"] = copy.deepcopy(new)

		fake = types.SimpleNamespace(
			conf=types.SimpleNamespace(maintenance_mode=1),
			db=types.SimpleNamespace(
				rollback=lambda: None, commit=lambda: events.append("commit"), sql_ddl=ddl
			),
			scrub=lambda name: name.lower().replace(" ", "_"),
			clear_cache=lambda **kw: None,
		)
		audit = types.SimpleNamespace(
			capture_joint_state=lambda **kw: copy.deepcopy(current),
			table_schema=lambda name: copy.deepcopy(
				current["je"]["schema"] if name == "Journal Entry" else current["models"][name]["schema"]
			),
		)
		with (
			patch.dict(sys.modules, {"frappe": fake, "audit_unified_purchase": audit}),
			patch.object(sys.modules["joint_release_guards"], "verified_quiescence", return_value=True),
			patch.object(module, "_assert_joint_invariants", lambda *a, **kw: None),
			patch.object(module, "capture_joint_metadata", lambda **kw: copy.deepcopy(current["metadata"])),
			patch.object(module, "_write_scope", write_scope),
		):
			return module.restore_joint_metadata(path, **kwargs)

	def test_fully_applied_rollback_refuses_missing_new_metadata_column_index_or_model_before_writes(self):
		module = self.metadata_module()
		for missing in ("job", "column", "index", "model"):
			with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "receipt.json"
				_, _, after = self.rollback_fixture(module, path)
				current = copy.deepcopy(after)
				if missing == "job":
					current["metadata"]["scope"]["Scheduled Job Type"] = []
				elif missing == "model":
					current["models"]["Operating Expense Source"]["schema"] = None
				else:
					current["je"]["schema"]["indexes"].pop("custom_operating_event_key")
					if missing == "column":
						current["je"]["schema"]["columns"].pop("custom_operating_event_key")
				original, first, events = copy.deepcopy(current), path.read_bytes(), []
				with self.assertRaisesRegex(AssertionError, "recorded|applied|drift"):
					self.mocked_rollback(module, path, current, events)
				self.assertEqual(current, original)
				self.assertEqual(path.read_bytes(), first)
				self.assertEqual(events, [])

	def test_recorded_pending_rollback_before_and_after_native_drop_are_recoverable(self):
		module = self.metadata_module()
		for applied in (False, True):
			with self.subTest(applied=applied), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "receipt.json"
				receipt, before, after = self.rollback_fixture(module, path)
				model_schema = after["models"]["Operating Expense Source"]["schema"]
				receipt.plan(
					"rollback-table-operating_expense_source",
					model_schema,
					None,
					kind="rollback-ddl",
					doctype="Operating Expense Source",
					sql="DROP TABLE `tabOperating Expense Source`",
				)
				current = copy.deepcopy(after)
				if applied:
					current["models"]["Operating Expense Source"]["schema"] = None
				self.assertTrue(self.mocked_rollback(module, path, current, [])["restored"])
				self.assertEqual(current["je"], before["je"])
				self.assertEqual(current["models"], before["models"])
				self.assertEqual(current["metadata"], before["metadata"])

	def test_interrupted_apply_refuses_unexplained_missing_completed_ddl_and_metadata(self):
		module = self.metadata_module()
		for missing in ("job", "column", "index", "model"):
			with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "receipt.json"
				receipt, before, after = self.rollback_fixture(module, path)
				receipt.plan(
					"metadata", before["metadata"]["scope"], after["metadata"]["scope"], kind="metadata"
				)
				receipt.complete("metadata", after["metadata"]["scope"])
				receipt.plan(
					"journal",
					before["je"]["schema"],
					after["je"]["schema"],
					kind="ddl",
					doctype="Journal Entry",
				)
				receipt.complete("journal", after["je"]["schema"])
				receipt.plan(
					"model",
					None,
					after["models"]["Operating Expense Source"]["schema"],
					kind="ddl",
					doctype="Operating Expense Source",
				)
				receipt.complete("model", after["models"]["Operating Expense Source"]["schema"])
				state = copy.deepcopy(receipt.state)
				state["status"] = "applying"
				state.pop("after")
				receipt._save(state)
				current = copy.deepcopy(after)
				if missing == "job":
					current["metadata"]["scope"]["Scheduled Job Type"] = []
				elif missing == "model":
					current["models"]["Operating Expense Source"]["schema"] = None
				else:
					current["je"]["schema"]["indexes"].pop("custom_operating_event_key")
					if missing == "column":
						current["je"]["schema"]["columns"].pop("custom_operating_event_key")
				first, events = path.read_bytes(), []
				with self.assertRaisesRegex(AssertionError, "recorded|drift"):
					self.mocked_rollback(module, path, current, events)
				self.assertEqual(events, [])
				self.assertEqual(path.read_bytes(), first)

	def test_pending_metadata_subset_is_recoverable_but_completed_scope_requires_exact_rows(self):
		module = self.metadata_module()
		for completed in (False, True):
			with self.subTest(completed=completed), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "receipt.json"
				fixture, before, after = self.rollback_fixture(module, Path(directory) / "fixture.json")
				contract = copy.deepcopy(fixture.state["contract"])
				contract["metadata_plan"]["scope"]["Scheduled Job Type"].append(
					{"name": "second-planned-job", "method": "synthetic", "creation": "frozen"}
				)
				receipt = self.module().DDLReceipt.create(path, fixture.state["identity"], before, contract)
				receipt.plan(
					"metadata",
					before["metadata"]["scope"],
					contract["metadata_plan"]["scope"],
					kind="metadata",
				)
				current = copy.deepcopy(before)
				current["audit"]["release_sources_all"] = after["audit"]["release_sources_all"]
				current["metadata"]["scope"] = copy.deepcopy(after["metadata"]["scope"])
				if completed:
					receipt.complete("metadata", contract["metadata_plan"]["scope"])
					first, events = path.read_bytes(), []
					with self.assertRaisesRegex(AssertionError, "recorded|drift"):
						self.mocked_rollback(module, path, current, events)
					self.assertEqual(events, [])
					self.assertEqual(path.read_bytes(), first)
				else:
					self.assertTrue(self.mocked_rollback(module, path, current, [])["restored"])
					self.assertEqual(current["metadata"], before["metadata"])

	def test_pending_rollback_metadata_resumes_from_exact_recorded_partial_rows(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			fixture, before, after = self.rollback_fixture(module, Path(directory) / "fixture.json")
			after["metadata"]["scope"]["Scheduled Job Type"].append(
				{"name": "second-planned-job", "method": "synthetic", "creation": "frozen"}
			)
			contract = copy.deepcopy(fixture.state["contract"])
			contract["metadata_plan"]["scope"] = after["metadata"]["scope"]
			path = Path(directory) / "receipt.json"
			receipt = self.module().DDLReceipt.create(path, fixture.state["identity"], before, contract)
			receipt.finish(after)
			receipt.plan(
				"rollback-metadata",
				after["metadata"]["scope"],
				before["metadata"]["scope"],
				kind="rollback-metadata",
			)
			current = copy.deepcopy(after)
			current["metadata"]["scope"]["Scheduled Job Type"].pop()
			self.assertTrue(self.mocked_rollback(module, path, current, [])["restored"])
			self.assertEqual(current["metadata"], before["metadata"])

	def test_resumed_rollback_refuses_unrecorded_other_schema_or_metadata_loss(self):
		module = self.metadata_module()
		for missing in ("job", "index"):
			with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "receipt.json"
				receipt, _, after = self.rollback_fixture(module, path)
				receipt.plan(
					"rollback-table-operating_expense_source",
					after["models"]["Operating Expense Source"]["schema"],
					None,
					kind="rollback-ddl",
					doctype="Operating Expense Source",
				)
				current = copy.deepcopy(after)
				current["models"]["Operating Expense Source"]["schema"] = None
				if missing == "job":
					current["metadata"]["scope"]["Scheduled Job Type"] = []
				else:
					current["je"]["schema"]["indexes"].pop("custom_operating_event_key")
				first, events = path.read_bytes(), []
				with self.assertRaisesRegex(AssertionError, "recorded|drift"):
					self.mocked_rollback(module, path, current, events)
				self.assertEqual(events, [])
				self.assertEqual(path.read_bytes(), first)

	def test_restored_receipt_is_noop_only_at_exact_original_baseline(self):
		module = self.metadata_module()
		for drift in (False, True):
			with self.subTest(drift=drift), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "receipt.json"
				receipt, before, after = self.rollback_fixture(module, path)
				receipt.restored()
				current = copy.deepcopy(before)
				if drift:
					current["metadata"]["scope"] = copy.deepcopy(after["metadata"]["scope"])
				first, events = path.read_bytes(), []
				if drift:
					with self.assertRaisesRegex(AssertionError, "recorded|baseline|drift"):
						self.mocked_rollback(module, path, current, events, source_phase="before")
				else:
					self.assertTrue(
						self.mocked_rollback(module, path, current, events, source_phase="before")["restored"]
					)
				self.assertEqual(events, [])
				self.assertEqual(path.read_bytes(), first)

	def test_applied_rollback_on_old_image_normalizes_only_pinned_source_maps(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			_, before, after = self.rollback_fixture(module, path)
			current = copy.deepcopy(after)
			current["audit"] = copy.deepcopy(before["audit"])
			self.assertTrue(
				self.mocked_rollback(module, path, current, [], source_phase="before")["restored"]
			)

	def test_contract_rejects_effective_model_customizations_before_native_meta_absorption(self):
		module = self.metadata_module()
		self.assertTrue(
			hasattr(module, "_assert_no_joint_customizations"),
			"Read-only effective-metadata preflight is missing",
		)
		cases = [("Custom Field", {"dt": name, "fieldname": "unapproved"}) for name in module.JOINT_MODELS]
		cases += [
			("Property Setter", {"doc_type": name, "field_name": "amount"}) for name in module.JOINT_MODELS
		]
		cases += [
			("Custom DocPerm", {"parent": name, "parenttype": None, "role": "All"})
			for name in module.JOINT_MODELS
		]
		cases += [
			(
				"Property Setter",
				{"doc_type": "Journal Entry", "field_name": key, "property": "read_only", "value": "0"},
			)
			for key in module.CUSTOM_FIELD_ORDER
		]
		for doctype, row in cases:
			with self.subTest(doctype=doctype, row=row):
				events = []

				def sql(query, values=(), **kwargs):
					self.assertTrue(str(query).lstrip().lower().startswith("select"))
					return (
						[dict(row, name="unapproved-metadata")]
						if "`tab" + doctype + "`" in str(query)
						else []
					)

				fake = types.SimpleNamespace(
					db=types.SimpleNamespace(
						sql=sql,
						commit=lambda: events.append("commit"),
						sql_ddl=lambda *a: events.append("DDL"),
					)
				)
				with (
					patch.dict(sys.modules, {"frappe": fake}),
					self.assertRaisesRegex(AssertionError, "customization"),
				):
					module._assert_no_joint_customizations()
				self.assertEqual(events, [])

	def test_existing_effective_journal_fields_preserve_all_frozen_native_behavior(self):
		module = self.metadata_module()
		self.assertTrue(
			hasattr(module, "_assert_frozen_je_fields"), "Effective frozen JE field comparison is missing"
		)
		field = {
			"fieldname": "custom_operating_source",
			"fieldtype": "Link",
			"options": "Operating Expense Source",
			"reqd": 0,
			"default": None,
			"hidden": 0,
			"read_only": 1,
			"no_copy": 1,
			"unique": 0,
			"permlevel": 0,
			"search_index": 0,
			"fetch_from": None,
			"description": None,
			"idx": 0,
			"dt": "Journal Entry",
			"docstatus": 0,
		}
		contract = {
			"definitions": {"Journal Entry-custom_operating_source": {"native": {"Custom Field": [field]}}},
			"native_metadata_schemas": {
				"DocField": {"columns": {flag: {} for flag in field if flag != "dt"}}
			},
		}

		class Field(dict):
			__getattr__ = dict.__getitem__

		original = dict(field, idx=151, is_custom_field=1)
		module._assert_frozen_je_fields(
			types.SimpleNamespace(fields=[Field(original)]), contract, (field["fieldname"],)
		)
		for flag in (
			"reqd",
			"default",
			"hidden",
			"read_only",
			"no_copy",
			"unique",
			"permlevel",
			"options",
			"search_index",
			"fetch_from",
			"description",
		):
			with self.subTest(flag=flag), self.assertRaisesRegex(AssertionError, "effective|behavior"):
				module._assert_frozen_je_fields(
					types.SimpleNamespace(fields=[Field(dict(original, **{flag: "changed"}))]),
					contract,
					(field["fieldname"],),
				)

	def test_unrelated_customizations_remain_read_only_and_outside_frozen_scope(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "_assert_no_joint_customizations"))
		events = []

		def sql(query, values=(), **kwargs):
			self.assertTrue(str(query).lstrip().lower().startswith("select"))
			events.append((str(query), tuple(values)))
			return []

		with patch.dict(sys.modules, {"frappe": types.SimpleNamespace(db=types.SimpleNamespace(sql=sql))}):
			module._assert_no_joint_customizations()
		self.assertEqual(len(events), 4)
		self.assertTrue(
			all(
				"Journal Entry" not in values or set(module.CUSTOM_FIELD_ORDER) <= set(values)
				for _, values in events
			)
		)

	def test_native_planning_virtualizes_cache_fills_but_forbids_real_cache_sql_and_commit_mutations(self):
		module = self.metadata_module()
		events = []
		cache = types.SimpleNamespace(
			**{
				name: lambda *a, **kw: events.append("real-cache")
				for name in (
					"get_value",
					"set_value",
					"delete_value",
					"hget",
					"set",
					"delete",
					"hset",
					"hdel",
					"sadd",
					"srem",
					"publish",
					"flushdb",
					"flushall",
				)
			}
		)
		fake = types.SimpleNamespace(
			get_meta=lambda *a, **kw: "meta",
			cache=cache,
			client_cache=types.SimpleNamespace(
				get_value=cache.get_value, set_value=cache.set_value, delete_value=cache.delete_value
			),
			db=types.SimpleNamespace(
				sql=lambda query, *a, **kw: [query],
				sql_ddl=lambda *a, **kw: events.append("real-ddl"),
				commit=lambda: events.append("commit"),
				rollback=lambda: events.append("rollback"),
			),
		)
		with patch.dict(sys.modules, {"frappe": fake}), module._read_only_native_planning() as queries:
			fake.cache.set_value("columns", ["name"])
			self.assertEqual(fake.cache.get_value("columns"), ["name"])
			self.assertEqual(fake.cache.get_value("generated", generator=lambda: 2), 2)
			generated = []

			def user_doc():
				generated.append("Administrator")
				return {"name": "Administrator"}

			self.assertEqual(
				fake.cache.hget("user_doc", "Administrator", user_doc), {"name": "Administrator"}
			)
			self.assertEqual(
				fake.cache.hget("user_doc", "Administrator", user_doc), {"name": "Administrator"}
			)
			self.assertEqual(generated, ["Administrator"])
			self.assertIsNone(fake.cache.hget("user_doc", "Administrator", shared=True))
			fake.client_cache.set_value("native-meta", "value")
			self.assertEqual(fake.client_cache.get_value("native-meta"), "value")
			self.assertEqual(fake.db.sql("select 1"), ["select 1"])
			fake.db.sql_ddl("captured-only")
			for action in (
				lambda: fake.db.sql("update anything"),
				fake.db.commit,
				fake.db.rollback,
				lambda: fake.cache.set("key", "value"),
				lambda: fake.cache.hset("user_doc", "Administrator", {}),
				fake.cache.flushdb,
			):
				with self.assertRaises(AssertionError):
					action()
			self.assertEqual(queries, ["captured-only"])
		self.assertEqual(events, [])

	def test_frozen_overlay_preserves_only_pinned_inventory_assets_and_appledouble_bytes(self):
		module = self.module()
		self.assertTrue(hasattr(module, "merge_frozen_branding_sources"))
		assets = (
			"public/dist/css-rtl/inventory_detail.bundle.YQO3JEGB.css",
			"public/dist/css/inventory_detail.bundle.TGF3MUFO.css",
			"public/dist/js/inventory_detail.bundle.KYKUWWJK.js",
		)
		legacy = {name + suffix: "pinned-" + name + suffix for name in assets for suffix in ("", ".map")}
		legacy.update({"services/._legacy.py": "appledouble", "._directory/source.py": "nested-appledouble"})
		base = dict(legacy, **{"hooks.py": "old", "services/original.py": "same"})
		candidate = {"hooks.py": "new", "services/original.py": "same", "page/new.js": "approved-new"}
		self.assertEqual(module.merge_frozen_branding_sources(base, candidate), dict(legacy, **candidate))
		for change in (
			"deleted-tracked",
			"unknown-base-extra",
			"replaced-dist",
			"replaced-appledouble",
			"new-appledouble",
			"incomplete-dist",
		):
			with self.subTest(change=change):
				old, new = dict(base), dict(candidate)
				if change == "deleted-tracked":
					new.pop("services/original.py")
				elif change == "unknown-base-extra":
					old["untracked-live.py"] = "do-not-ignore"
				elif change == "replaced-dist":
					new[assets[0]] = "different"
				elif change == "replaced-appledouble":
					new["services/._legacy.py"] = "different"
				elif change == "new-appledouble":
					new["._unapproved"] = "new"
				else:
					old.pop(assets[0] + ".map")
				with self.assertRaises(AssertionError):
					module.merge_frozen_branding_sources(old, new)

	def test_audit_includes_journal_entry_and_native_original_projection(self):
		source = (ROOT / "deploy/production/audit_unified_purchase.py").read_text()
		self.assertIn('"Journal Entry"', source)
		self.assertIn("def table_schema(", source)
		self.assertIn("def capture_joint_state(", source)
		self.assertIn("release_sources_all", source)

	def test_missing_uninstalled_preserved_app_is_recorded_and_installed_missing_source_aborts(self):
		path = ROOT / "deploy/production/audit_unified_purchase.py"
		with patch.dict(sys.modules, {"frappe": types.SimpleNamespace(get_installed_apps=lambda: [])}):
			spec = importlib.util.spec_from_file_location("audit", path)
			module = importlib.util.module_from_spec(spec)
			spec.loader.exec_module(module)
			with tempfile.TemporaryDirectory() as directory:
				module.BENCH = Path(directory)
				self.assertIsNone(module.source_digest("mobile_operations"))
				module.frappe.get_installed_apps = lambda: ["mobile_operations"]
				with self.assertRaises(AssertionError):
					module.source_digest("mobile_operations")
				for app in ("deeplinkerp_branding", "china_finance", "crm_integration"):
					with self.subTest(app=app), self.assertRaises(AssertionError):
						module.source_digest(app)

	def test_shell_quiesces_workers_before_new_image_and_keeps_durable_receipt_in_sites_volume(self):
		source = (ROOT / "deploy/production/deploy_unified_purchase.sh").read_text()
		self.assertIn("quiesce_release_workers() {", source)
		self.assertIn("--host-drain", source)
		self.assertNotIn('"${dc[@]}" stop ', source)
		self.assertIn("--joint-apply", source)
		self.assertIn("--joint-rollback", source)
		self.assertIn("/home/frappe/frappe-bench/sites/deeplinkerp.com/private/release-evidence/", source)
		self.assertLess(
			source.index("quiesce_release_workers\n"),
			source.index("# All six containers are staged stopped."),
		)

	def test_cli_refuses_ambiguous_actions_or_non_durable_receipt_before_connecting(self):
		module = self.metadata_module()
		fake = types.SimpleNamespace(
			init=lambda **kwargs: self.fail("Invalid CLI must not initialize a site")
		)
		cases = (
			("--joint-apply", "--joint-rollback"),
			("--joint-apply",),
			("--joint-rollback", "--candidate-sha", "a" * 40, "--receipt", "/tmp/non-durable.json"),
		)
		for args in cases:
			with (
				self.subTest(args=args),
				patch.dict(sys.modules, {"frappe": fake}),
				patch.object(sys, "argv", ["metadata", *args]),
				self.assertRaises(SystemExit),
			):
				module.main()


class PurchaseSourceReleaseCompatibilityTests(unittest.TestCase):
	module = JointReleaseGuardTests.module
	metadata_module = JointReleaseGuardTests.metadata_module
	schema = JointReleaseGuardTests.schema
	page_title_fixture = JointReleaseGuardTests.page_title_fixture
	page_title_plan = JointReleaseGuardTests.page_title_plan

	def active_plan_fixture(self, module):
		before, contract = self.page_title_fixture(module, title="运营支出")
		before["metadata"]["scope"]["DocType"] = []
		contract["model_schemas"] = {}
		for name, single in (("Operating Expense Source", 0), ("Operating Expense Sync Settings", 1)):
			row = {"name": name, "issingle": single, "idx": 0, "creation": "original"}
			before["metadata"]["scope"]["DocType"].append(row)
			contract["definitions"][name] = {
				"source": {"doctype": "DocType", "name": name},
				"native": {"DocType": [self.module().semantic_row(row)]},
			}
			contract["model_schemas"][name] = None if single else self.schema()
			before["models"][name] = {
				"schema": contract["model_schemas"][name],
				"rows": []
				if single
				else [{"name": f"source-{i}", "original_evidence": '{"manual": 1 }'} for i in range(372)],
			}
		before["operating_singles"] = [
			{"doctype": "Operating Expense Sync Settings", "field": "sync_enabled", "value": "0"}
		]
		return before, contract

	def test_joint_plan_preserves_372_existing_operating_rows_and_configured_single(self):
		module = self.metadata_module()
		before, contract = self.active_plan_fixture(module)
		original = copy.deepcopy(before)
		plan = self.page_title_plan(module, before, contract)
		self.assertEqual(plan["new_definitions"], [])
		self.assertEqual(plan["scope"], before["metadata"]["scope"])
		self.assertEqual(before, original)

	def test_current_contract_validation_is_read_only_and_does_not_replay_historical_business_state(self):
		module = self.metadata_module()
		before, contract = self.active_plan_fixture(module)
		before["audit"] = {
			"purchase_source_sync_enabled": True,
			"maintenance_mode": 0,
			"release_quiescent": False,
			"release_sources_all": {"deeplinkerp_branding": {"existing.py": "frozen"}},
		}
		with self.assertRaisesRegex(AssertionError, "quiescence"):
			self.page_title_plan(module, before, contract)
		self.assertTrue(hasattr(module, "verify_current_joint_contract"))
		original = copy.deepcopy(before)
		matching = {"scope": before["metadata"]["scope"], "new_definitions": [], "page_title_updates": []}
		with (
			patch.object(module, "_capture_joint_state", return_value=before),
			patch.object(module, "load_joint_contract", return_value=contract) as load_contract,
			patch.object(module, "_read_only_native_planning", contextlib.nullcontext),
			patch.object(module, "_joint_plan", return_value=matching) as plan,
		):
			result = module.verify_current_joint_contract()
			self.assertTrue(result["current_contract_verified"])
			self.assertEqual(result["source_sync_enabled"], True)
			self.assertEqual(result["release_sources_all"], before["audit"]["release_sources_all"])
			self.assertFalse(plan.call_args.kwargs["require_quiescent"])
			self.assertEqual(plan.call_args.args, (before, contract))
			load_contract.assert_called_once_with(require_quiescent=False)
		self.assertEqual(before, original)
		self.assertEqual(
			self.page_title_plan(module, before, contract, require_quiescent=False)["new_definitions"], []
		)

	def test_current_contract_refuses_missing_definitions_title_or_navigation_repairs(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "verify_current_joint_contract"))
		before, contract = self.active_plan_fixture(module)
		for kind in ("definition", "title", "navigation"):
			with self.subTest(kind=kind):
				plan = {
					"scope": copy.deepcopy(before["metadata"]["scope"]),
					"new_definitions": [],
					"page_title_updates": [],
				}
				if kind == "definition":
					plan["new_definitions"] = ["Purchase Fulfilment Link"]
				elif kind == "title":
					plan["page_title_updates"] = [{"name": "operating-expenses", "field": "title"}]
				else:
					plan["scope"]["Page"][0]["title"] = "unrecorded"
				with (
					patch.object(module, "_capture_joint_state", return_value=before),
					patch.object(module, "load_joint_contract", return_value=contract),
					patch.object(module, "_read_only_native_planning", contextlib.nullcontext),
					patch.object(module, "_joint_plan", return_value=plan),
					self.assertRaises(AssertionError),
				):
					module.verify_current_joint_contract()

	def test_active_model_and_single_cannot_be_recreated_without_matching_existing_metadata(self):
		module = self.metadata_module()
		before, contract = self.active_plan_fixture(module)
		before["metadata"]["scope"]["DocType"] = []
		with self.assertRaises(AssertionError):
			self.page_title_plan(module, before, contract)

	def invariant_fixture(self, module, *, baseline_phase=None):
		je = self.schema()
		for field in module.CUSTOM_FIELD_ORDER:
			je["columns"][field] = module._je_column(len(je["columns"]))
		je["indexes"]["custom_operating_event_key"] = [
			{
				"sequence": 1,
				"column": "custom_operating_event_key",
				"unique": 1,
				"prefix": None,
				"collation": "A",
				"type": "BTREE",
				"nullable": "YES",
			}
		]
		metadata = {
			"scope": {"Has Role": [], "Custom Field": []},
			"outside": {
				"Custom Field": module.digest(
					[{"name": "Purchase Order-custom_oa_purchase_expense", "fieldtype": "Data"}]
				)
			},
			"outside_rows": {
				"Custom Field": [{"name": "Purchase Order-custom_oa_purchase_expense", "fieldtype": "Data"}],
				"Has Role": [],
			},
		}
		rows = [{"name": f"source-{i}", "original_evidence": '{"manual": 1 }'} for i in range(372)]
		before = {
			"metadata": metadata,
			"je": {"schema": je, "rows": [{"name": "old-je"}], "original_columns": list(je["columns"])},
			"models": {"Operating Expense Source": {"schema": self.schema(), "rows": rows}},
			"operating_singles": [
				{"doctype": "Operating Expense Sync Settings", "field": "sync_enabled", "value": "0"}
			],
			"audit": {
				"release_sources_all": {"branding": "candidate"},
				"tables": {
					"Has Role": module.digest([]),
					"OA Purchase Request": module.digest([{"name": "OA-old", "manual": "keep"}]),
				},
				"schemas": {"Journal Entry": je},
				"singles": "same",
				"configuration_sha256": "same",
			},
		}
		contract = {
			"sources_after": before["audit"]["release_sources_all"],
			"model_schemas": {"Operating Expense Source": self.schema()},
			"custom_fields": dict.fromkeys(module.CUSTOM_FIELD_ORDER),
		}
		if baseline_phase is not None:
			apps = (
				"deeplinkerp_branding",
				"china_finance",
				"oa_purchase_request",
				"crm_integration",
				"frappe",
				"erpnext",
				"other_app",
			)
			sources = {app: {"source.py": app + "-before"} for app in apps}
			preserved = {app: app + "-package-before" for app in apps if app != "deeplinkerp_branding"}
			contract.update(
				sources_before=sources,
				preserved_before=preserved,
				sources_after=copy.deepcopy(sources),
				preserved_after=copy.deepcopy(preserved),
			)
			for app in ("deeplinkerp_branding", "china_finance", "oa_purchase_request"):
				contract["sources_after"][app]["source.py"] = app + "-after"
				if app in preserved:
					contract["preserved_after"][app] = app + "-package-after"
			before["audit"].update(
				release_sources_all=copy.deepcopy(contract["sources_" + baseline_phase]),
				preserved_apps=copy.deepcopy(contract["preserved_" + baseline_phase]),
			)
		return types.SimpleNamespace(state={"before": before, "contract": contract}), copy.deepcopy(before)

	def assert_invariants(self, module, receipt, current, *, source_phase="after"):
		fake = types.SimpleNamespace(db=types.SimpleNamespace(sql=lambda *a, **kw: [[0]]))
		with patch.dict(sys.modules, {"frappe": fake}):
			module._assert_joint_invariants(receipt, current, source_phase=source_phase)

	def test_receipt_source_baseline_matches_its_image_phase_without_mutation(self):
		module = self.metadata_module()
		for baseline_phase in ("before", "after"):
			for source_phase in ("before", "after"):
				with self.subTest(baseline_phase=baseline_phase, source_phase=source_phase):
					receipt, current = self.invariant_fixture(module, baseline_phase=baseline_phase)
					contract = receipt.state["contract"]
					current["audit"].update(
						release_sources_all=copy.deepcopy(contract["sources_" + source_phase]),
						preserved_apps=copy.deepcopy(contract["preserved_" + source_phase]),
					)
					original, snapshot = copy.deepcopy(receipt.state), copy.deepcopy(current)
					self.assert_invariants(module, receipt, current, source_phase=source_phase)
					self.assertEqual(receipt.state, original)
					self.assertEqual(current, snapshot)

	def test_image_phase_matching_keeps_every_app_source_and_package_protected(self):
		module = self.metadata_module()
		for location in ("baseline", "current"):
			for drift in (
				"native-source",
				"oa-source",
				"missing-source",
				"extra-source",
				"package",
				"mixed-package-phase",
				"missing-package",
				"extra-package",
			):
				with self.subTest(location=location, drift=drift):
					receipt, current = self.invariant_fixture(module, baseline_phase="after")
					contract = receipt.state["contract"]
					current["audit"].update(
						release_sources_all=copy.deepcopy(contract["sources_before"]),
						preserved_apps=copy.deepcopy(contract["preserved_before"]),
					)
					audit = receipt.state["before"]["audit"] if location == "baseline" else current["audit"]
					if drift in ("native-source", "oa-source"):
						audit["release_sources_all"][
							"frappe" if drift == "native-source" else "oa_purchase_request"
						]["source.py"] = "unapproved"
					elif drift == "missing-source":
						audit["release_sources_all"].pop("other_app")
					elif drift == "extra-source":
						audit["release_sources_all"]["unexpected_app"] = {}
					elif drift == "package":
						audit["preserved_apps"]["crm_integration"] = "unapproved"
					elif drift == "mixed-package-phase":
						audit["preserved_apps"] = copy.deepcopy(
							contract["preserved_before" if location == "baseline" else "preserved_after"]
						)
					elif drift == "missing-package":
						audit["preserved_apps"].pop("other_app")
					else:
						audit["preserved_apps"]["unexpected_app"] = "unapproved"
					with self.assertRaises(AssertionError):
						self.assert_invariants(module, receipt, current, source_phase="before")

	def test_joint_invariants_accept_exact_active_business_rows_and_single(self):
		module = self.metadata_module()
		receipt, current = self.invariant_fixture(module)
		self.assert_invariants(module, receipt, current)

	def test_active_row_or_single_drift_is_rejected_without_normalization(self):
		module = self.metadata_module()
		for changed in ("row", "removed", "added", "single", "outside"):
			with self.subTest(changed=changed):
				receipt, current = self.invariant_fixture(module)
				if changed == "row":
					current["models"]["Operating Expense Source"]["rows"][-1]["original_evidence"] = (
						'{"manual":1}'
					)
				elif changed == "removed":
					current["models"]["Operating Expense Source"]["rows"].pop()
				elif changed == "added":
					current["models"]["Operating Expense Source"]["rows"].append({"name": "new"})
				elif changed == "single":
					current["operating_singles"][0]["value"] = "1"
				else:
					current["metadata"]["outside_rows"]["Custom Field"][0]["fieldtype"] = "Link"
				with self.assertRaises(AssertionError):
					self.assert_invariants(module, receipt, current)

	def test_only_contract_oa_fields_are_in_scope_not_existing_po_or_native_oa_flags(self):
		module = self.metadata_module()
		fields = module.SOURCE_FIELD_ORDER
		self.assertEqual(len(fields), 13)
		fake = types.SimpleNamespace(get_app_path=lambda app, filename: str(ROOT / app / filename))
		with patch.dict(sys.modules, {"frappe": fake}):
			for field in fields:
				self.assertTrue(
					module._in_joint_scope(
						"Custom Field",
						{
							"name": "OA Purchase Request-" + field,
							"dt": "OA Purchase Request",
							"fieldname": field,
						},
					)
				)
				self.assertTrue(
					module._in_joint_scope(
						"Custom Field",
						{"name": "orphan-alias", "dt": "OA Purchase Request", "fieldname": field},
					)
				)
			for dt, field in (
				("Purchase Order", "custom_oa_purchase_expense"),
				("OA Purchase Request", "source_stale"),
				("OA Purchase Request", "target_company"),
			):
				self.assertFalse(
					module._in_joint_scope(
						"Custom Field", {"name": dt + "-" + field, "dt": dt, "fieldname": field}
					)
				)

	def test_source_cf_definitions_reuse_installer_without_invoking_it_and_keep_security(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "_source_custom_fields"))
		fake = types.SimpleNamespace(get_app_path=lambda app, filename: str(ROOT / app / filename))
		with patch.dict(sys.modules, {"frappe": fake}):
			fields = module._source_custom_fields()
		self.assertEqual(len(fields), 13)
		for name, field in fields.items():
			visible = name in {
				"custom_purchase_beneficiary_company",
				"custom_purchase_company_proposal",
				"custom_purchase_project",
				"custom_purchase_pending_reason",
			}
			self.assertEqual(
				(field.get("hidden", 0), field["read_only"], field["no_copy"]), (int(not visible), 1, 1)
			)
			self.assertFalse(field.get("default") or field.get("reqd"))
			self.assertEqual(field.get("unique", 0), int(name == "custom_purchase_source_id"))
			self.assertEqual(field.get("permlevel", 0), 9 if field["fieldtype"] == "Long Text" else 0)

	def test_scheduled_definitions_match_only_their_own_method_and_preserve_original_identity(self):
		module = self.metadata_module()
		source_method = "deeplinkerp_branding.services.purchase_source_service.scheduled_sync"
		rows = [
			{
				"name": "old-native-id",
				"method": module.OPERATING_METHOD,
				"frequency": "Cron",
				"cron_format": "*/15 * * * *",
				"creation": "original",
			},
			{
				"name": source_method,
				"method": source_method,
				"frequency": "Cron",
				"cron_format": "*/15 * * * *",
				"creation": "new",
			},
		]
		scope = {"Scheduled Job Type": rows}
		for row in rows:
			definition = {
				"source": {"doctype": "Scheduled Job Type", "name": row["method"], "method": row["method"]},
				"native": {"Scheduled Job Type": [self.module().semantic_row(row)]},
			}
			self.assertTrue(module._definition_matches(scope, row["method"], definition))
		self.assertEqual(rows[0]["name"], "old-native-id")
		scope["Scheduled Job Type"].append(dict(rows[1], name="duplicate"))
		with self.assertRaises(AssertionError):
			module._definition_matches(scope, source_method, definition)

	def test_scheduled_runtime_is_preserved_but_definition_and_security_drift_is_rejected(self):
		module = self.metadata_module()
		row = {
			"name": "original-job-id",
			"method": module.OPERATING_METHOD,
			"frequency": "Cron",
			"cron_format": "*/15 * * * *",
			"stopped": 0,
			"server_script": None,
			"last_execution": "2026-10-06 08:00:00",
		}
		definition = {
			"source": {"doctype": "Scheduled Job Type", "method": module.OPERATING_METHOD},
			"native": {"Scheduled Job Type": [self.module().semantic_row(dict(row, last_execution=None))]},
		}
		scope = {"Scheduled Job Type": [row]}
		original = copy.deepcopy(scope)
		self.assertTrue(module._definition_matches(scope, module.OPERATING_METHOD, definition))
		self.assertEqual(scope, original)
		for flag in ("stopped", "server_script", "frequency", "cron_format"):
			with self.subTest(flag=flag), self.assertRaises(AssertionError):
				module._definition_matches(
					{"Scheduled Job Type": [dict(row, **{flag: "unapproved"})]},
					module.OPERATING_METHOD,
					definition,
				)

	def test_existing_dedicated_source_logging_flags_are_preserved_without_rewriting_jobs(self):
		module = self.metadata_module()
		for method in module.SCHEDULED_METHODS:
			for logging in (0, 1):
				with self.subTest(method=method, create_log=logging):
					row = {
						"name": "original-job-id",
						"method": method,
						"frequency": "Cron",
						"cron_format": "*/15 * * * *",
						"stopped": 0,
						"server_script": None,
						"create_log": logging,
						"last_execution": "2026-10-07 08:45:03.082272",
						"creation": "original",
						"modified": "original",
					}
					definition = {
						"source": {"doctype": "Scheduled Job Type", "method": method},
						"native": {
							"Scheduled Job Type": [
								self.module().semantic_row(dict(row, create_log=0, last_execution=None))
							]
						},
					}
					scope = {"Scheduled Job Type": [row]}
					original = copy.deepcopy(scope)
					self.assertTrue(module._definition_matches(scope, method, definition))
					self.assertEqual(scope, original)
					for flag in ("stopped", "server_script", "frequency", "cron_format"):
						with self.subTest(flag=flag), self.assertRaises(AssertionError):
							module._definition_matches(
								{"Scheduled Job Type": [dict(row, **{flag: "unapproved"})]},
								method,
								definition,
							)

	def test_scheduled_logging_compatibility_rejects_invalid_flags_and_explicit_policy_changes(self):
		module = self.metadata_module()
		for method in module.SCHEDULED_METHODS:
			row = {
				"name": "original-job-id",
				"method": method,
				"frequency": "Cron",
				"cron_format": "*/15 * * * *",
				"create_log": 0,
			}
			definition = {
				"source": {"doctype": "Scheduled Job Type", "method": method},
				"native": {"Scheduled Job Type": [self.module().semantic_row(row)]},
			}
			for invalid in (None, -1, 2, "1", True, False, 0.0, 1.0):
				with self.subTest(method=method, create_log=invalid), self.assertRaises(AssertionError):
					module._definition_matches(
						{"Scheduled Job Type": [dict(row, create_log=invalid)]}, method, definition
					)
			for required in (0, 1):
				with self.subTest(method=method, explicit=required):
					policy = copy.deepcopy(definition)
					policy["source"]["create_log"] = required
					policy["native"]["Scheduled Job Type"][0]["create_log"] = required
					self.assertTrue(
						module._definition_matches(
							{"Scheduled Job Type": [dict(row, create_log=required)]}, method, policy
						)
					)
					with self.assertRaises(AssertionError):
						module._definition_matches(
							{"Scheduled Job Type": [dict(row, create_log=1 - required)]}, method, policy
						)

	def test_oa_ddl_guard_allows_exact_role_native_types_defaults_and_full_unique_identity(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "_validate_oa_ddl"))
		fields = self.source_fields(module)
		for name, field in fields.items():
			kind = {
				"Data": "varchar(140)",
				"Link": "varchar(140)",
				"Long Text": "longtext",
				"Small Text": "text",
				"Check": "tinyint(4) NOT NULL DEFAULT 0",
				"Datetime": "datetime(6)",
			}[field["fieldtype"]]
			module._validate_oa_ddl(
				f"ALTER TABLE `tabOA Purchase Request` ADD COLUMN `{name}` {kind}", set(fields), fields
			)
		module._validate_oa_ddl(
			"ALTER TABLE `tabOA Purchase Request` ADD UNIQUE INDEX IF NOT EXISTS custom_purchase_source_id (`custom_purchase_source_id`)",
			set(fields),
			fields,
		)
		for sql in (
			"ALTER TABLE `tabPurchase Order` ADD COLUMN `custom_purchase_source_id` varchar(140)",
			"ALTER TABLE `tabOA Purchase Request` MODIFY COLUMN `currency` varchar(140)",
			"ALTER TABLE `tabOA Purchase Request` ADD COLUMN `custom_purchase_source_json` varchar(140)",
			"ALTER TABLE `tabOA Purchase Request` ADD COLUMN `custom_purchase_source_id` varchar(140) NOT NULL",
			"ALTER TABLE `tabOA Purchase Request` ADD UNIQUE INDEX IF NOT EXISTS custom_purchase_source_id (`custom_purchase_source_id`(40))",
		):
			with self.subTest(sql=sql), self.assertRaises(AssertionError):
				module._validate_oa_ddl(sql, set(fields), fields)
		for kind in (
			"tinyint",
			"tinyint NOT NULL DEFAULT 0",
			"tinyint(1) NOT NULL DEFAULT 0",
			"tinyint(4) NOT NULL DEFAULT 1",
			"varchar(140)",
			"tinyint(4) NOT NULL DEFAULT 0 UNIQUE",
		):
			with self.subTest(kind=kind), self.assertRaises(AssertionError):
				module._validate_oa_ddl(
					"ALTER TABLE `tabOA Purchase Request` ADD COLUMN `custom_purchase_company_confirmed` "
					+ kind,
					set(fields),
					fields,
				)

	def test_pending_oa_schema_intent_accepts_only_exact_recorded_before_or_after(self):
		module = self.metadata_module()
		for state in ("before", "after", "foreign"):
			with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
				before = {
					"metadata": {"scope": {}},
					"je": {"schema": self.schema()},
					"models": {},
					"oa": {"schema": self.schema()},
				}
				after_schema = copy.deepcopy(before["oa"]["schema"])
				after_schema["columns"]["custom_purchase_source_json"] = {"type": "longtext"}
				receipt = self.module().DDLReceipt.create(
					Path(directory) / "receipt.json",
					{"candidate_sha": "a" * 40, "contract_sha256": "b" * 64},
					before,
					{},
				)
				receipt.plan(
					"oa-column",
					before["oa"]["schema"],
					after_schema,
					kind="ddl",
					doctype="OA Purchase Request",
				)
				current = copy.deepcopy(before)
				if state != "before":
					current["oa"]["schema"] = copy.deepcopy(after_schema)
				if state == "foreign":
					current["oa"]["schema"]["columns"]["unapproved"] = {}
				if state == "foreign":
					with self.assertRaises(AssertionError):
						module._assert_recorded_rollback_state(receipt, current)
				else:
					module._assert_recorded_rollback_state(receipt, current)

	def source_fields(self, module):
		with patch.dict(
			sys.modules,
			{"frappe": types.SimpleNamespace(get_app_path=lambda app, filename: str(ROOT / app / filename))},
		):
			return module._source_custom_fields()

	def test_source_schema_additions_keep_check_zero_datetime_and_nullable_links(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "_source_schema_additions"))
		before = {"schema": self.schema()}
		fields = self.source_fields(module)
		additions = module._source_schema_additions(before, fields)
		self.assertEqual(set(additions["columns"]), set(fields))
		self.assertEqual(set(additions["indexes"]), {"custom_purchase_source_id"})
		for name, definition in additions["columns"].items():
			kind = fields[name]["fieldtype"]
			self.assertEqual(
				definition["type"],
				{
					"Data": "varchar(140)",
					"Link": "varchar(140)",
					"Long Text": "longtext",
					"Small Text": "text",
					"Check": "tinyint(4)",
					"Datetime": "datetime(6)",
				}[kind],
			)
			self.assertEqual(
				(definition["nullable"], definition["default_value"]),
				("NO", "0") if kind == "Check" else ("YES", "NULL"),
			)
			if kind in {"Check", "Datetime"}:
				self.assertIsNone(definition["charset"])
				self.assertIsNone(definition["collation"])
		index = additions["indexes"]["custom_purchase_source_id"]
		self.assertEqual((len(index), index[0]["unique"], index[0]["prefix"]), (1, 1, None))
		after = copy.deepcopy(before)
		for kind in additions:
			after["schema"][kind].update(additions[kind])
		self.assertEqual(module._source_schema_additions(after, fields), {"columns": {}, "indexes": {}})

	def test_original_oa_projection_is_held_in_snapshot_after_new_null_columns(self):
		queries = []
		fake = types.SimpleNamespace(
			db=types.SimpleNamespace(
				sql=lambda query, **kw: queries.append(query)
				or ([{"name": "OA-old", "manual": "keep"}] if "tabOA Purchase Request`" in query else [])
			)
		)
		with patch.dict(sys.modules, {"frappe": fake}):
			spec = importlib.util.spec_from_file_location(
				"audit", ROOT / "deploy/production/audit_unified_purchase.py"
			)
			audit = importlib.util.module_from_spec(spec)
			spec.loader.exec_module(audit)
		module = self.metadata_module()
		schema = self.schema()
		with (
			patch.dict(sys.modules, {"procurement_release_metadata": module}),
			patch.object(
				audit,
				"table_schema",
				side_effect=lambda dt: schema if dt in {"Journal Entry", "OA Purchase Request"} else None,
			),
			patch.object(audit, "capture_audit", return_value={}),
			patch.object(module, "capture_joint_metadata", return_value={}),
			patch.object(module, "_native_reversal_contract", return_value={"tables": []}),
		):
			state = audit.capture_joint_state(
				original_columns=["name"], original_oa_columns=["name", "manual"]
			)
		self.assertEqual(state["oa"]["original_columns"], ["name", "manual"])
		self.assertEqual(state["oa"]["rows"], [{"name": "OA-old", "manual": "keep"}])
		self.assertIn("select `name`,`manual` from `tabOA Purchase Request` order by name", queries)

	def test_oa_guard_preserves_original_rows_and_refuses_non_null_new_fields(self):
		module = self.metadata_module()
		receipt, current = self.invariant_fixture(module)
		fields = self.source_fields(module)
		before_oa = {
			"schema": self.schema(),
			"rows": [{"name": "OA-old", "manual": "keep"}],
			"original_columns": ["name", "manual"],
		}
		receipt.state["before"]["oa"] = before_oa
		receipt.state["contract"]["source_custom_fields"] = fields
		current["oa"] = copy.deepcopy(before_oa)
		for kind, values in module._source_schema_additions(before_oa, fields).items():
			current["oa"]["schema"][kind].update(values)
		receipt.state["steps"] = [
			{
				"id": "recorded-oa-schema",
				"kind": "ddl",
				"doctype": module.OA_DOCTYPE,
				"status": "complete",
				"before": before_oa["schema"],
				"expected_after": current["oa"]["schema"],
			}
		]
		for snapshot in (receipt.state["before"], current):
			snapshot["audit"]["schemas"]["OA Purchase Request"] = snapshot["oa"]["schema"]
		self.assert_invariants(module, receipt, current)
		current["oa"]["rows"][0]["manual"] = "changed"
		with self.assertRaises(AssertionError):
			self.assert_invariants(module, receipt, current)
		current["oa"]["rows"][0]["manual"] = "keep"
		with (
			patch.dict(
				sys.modules,
				{"frappe": types.SimpleNamespace(db=types.SimpleNamespace(sql=lambda *a, **kw: [[1]]))},
			),
			self.assertRaisesRegex(AssertionError, "non-NULL"),
		):
			module._assert_joint_invariants(receipt, current)

	def test_common_invariant_rejects_even_approved_schema_changes_without_exact_latest_intent(self):
		module = self.metadata_module()
		fields = self.source_fields(module)
		for scenario in (
			"oa_without_intent",
			"oa_pending_extra",
			"oa_completed_missing",
			"je_without_intent",
		):
			with self.subTest(scenario=scenario):
				receipt, current = self.invariant_fixture(module)
				receipt.state.update(status="applying", steps=[])
				if scenario == "je_without_intent":
					key = module.CUSTOM_FIELD_ORDER[-1]
					receipt.state["before"]["je"]["schema"]["columns"].pop(key)
				else:
					original = {"schema": self.schema(), "rows": [], "original_columns": ["name"]}
					for key in module.SOURCE_FIELD_ORDER[:5]:
						original["schema"]["columns"][key] = module._source_column(
							fields[key], len(original["schema"]["columns"])
						)
					original["schema"]["indexes"]["custom_purchase_source_id"] = module._source_index()
					receipt.state["before"]["oa"] = original
					receipt.state["contract"]["source_custom_fields"] = fields
					current["oa"] = copy.deepcopy(original)
					first, second = module.SOURCE_FIELD_ORDER[5:7]
					expected = copy.deepcopy(original["schema"])
					expected["columns"][first] = module._source_column(
						fields[first], len(expected["columns"])
					)
					if scenario != "oa_completed_missing":
						current["oa"]["schema"] = copy.deepcopy(expected)
					if scenario == "oa_pending_extra":
						current["oa"]["schema"]["columns"][second] = module._source_column(
							fields[second], len(expected["columns"])
						)
					if scenario != "oa_without_intent":
						receipt.state["steps"] = [
							{
								"id": "first-role",
								"kind": "ddl",
								"doctype": module.OA_DOCTYPE,
								"status": "pending" if scenario == "oa_pending_extra" else "complete",
								"before": original["schema"],
								"expected_after": expected,
							}
						]
					for snapshot in (receipt.state["before"], current):
						snapshot["audit"]["schemas"][module.OA_DOCTYPE] = snapshot["oa"]["schema"]
				with self.assertRaisesRegex(AssertionError, "schema.*intent"):
					self.assert_invariants(module, receipt, current)

	def test_enabled_source_sync_requires_recorded_quiescence_and_unchanged_flag(self):
		module = self.metadata_module()
		receipt, current = self.invariant_fixture(module)
		current["audit"]["purchase_source_sync_enabled"] = True
		receipt.state["before"]["audit"]["purchase_source_sync_enabled"] = True
		with self.assertRaisesRegex(AssertionError, "sync|quiescence"):
			self.assert_invariants(module, receipt, current)
		for audit in (receipt.state["before"]["audit"], current["audit"]):
			audit.update(maintenance_mode=1, release_quiescent=True)
		self.assert_invariants(module, receipt, current)
		for drift in ("flag", "maintenance", "quiescence"):
			with self.subTest(drift=drift):
				changed = copy.deepcopy(current)
				changed["audit"][
					{
						"flag": "purchase_source_sync_enabled",
						"maintenance": "maintenance_mode",
						"quiescence": "release_quiescent",
					}[drift]
				] = False
				with self.assertRaises(AssertionError):
					self.assert_invariants(module, receipt, changed)

	def native_field_boundary(self, module, path, *, crash=None, crm_only=False):
		"""Real apply/receipt/rollback guards, with only native IO/DDL substituted."""
		receipt, current = self.invariant_fixture(module)
		fields = self.source_fields(module)
		current["oa"] = {
			"schema": self.schema(),
			"rows": [{"name": "OA-old", "manual": "keep"}],
			"original_columns": ["name", "manual"],
		}
		current["oa"]["schema"]["columns"]["manual"] = module._je_column(1)
		current["audit"]["schemas"]["OA Purchase Request"] = current["oa"]["schema"]
		current["audit"]["preserved_apps"] = {"china_finance": "finance", "crm_integration": "crm"}
		current["audit"]["tables"]["Journal Entry"] = module.digest(current["je"]["rows"])
		current["audit"]["purchase_source_sync_enabled"] = False
		current["audit"]["oa_new_columns"] = {}
		for name in module.JOINT_MODELS:
			current["models"].setdefault(name, {"schema": None, "rows": []})
		current["audit"]["operating_models"] = {
			name: {"schema": model["schema"], "rows": module.digest(model["rows"])}
			for name, model in current["models"].items()
		}
		before = copy.deepcopy(current)
		contract = dict(
			receipt.state["contract"],
			custom_fields={},
			source_custom_fields=fields,
			model_schemas={name: model["schema"] for name, model in current["models"].items()},
		)
		plan = {
			"scope": copy.deepcopy(current["metadata"]["scope"]),
			"new_definitions": [],
			"page_title_updates": [],
		}
		plan["scope"]["Custom Field"] = [
			dict(field, name="OA Purchase Request-" + key, dt="OA Purchase Request")
			for key, field in fields.items()
		]
		plan["scope"]["Scheduled Job Type"] = [
			{"name": "preserved-operating-job", "method": module.OPERATING_METHOD},
			{"name": module.PURCHASE_SOURCE_METHOD, "method": module.PURCHASE_SOURCE_METHOD},
		]
		before["metadata"]["scope"]["Scheduled Job Type"] = [plan["scope"]["Scheduled Job Type"][0]]
		current["metadata"]["scope"]["Scheduled Job Type"] = copy.deepcopy(
			before["metadata"]["scope"]["Scheduled Job Type"]
		)
		crm_fields = {}
		if crm_only:
			crm_fields = {
				dt: {
					key: {
						"fieldname": key,
						"fieldtype": "Float"
						if key == "custom_crm_source_unit_price"
						else "Check"
						if key == "custom_crm_historical_replay"
						else "Small Text"
						if key == "custom_crm_repost_ids"
						else "Data",
					}
					for key in names
				}
				for dt, names in module.CRM_FIELD_NAMES.items()
			}
			current["crm_only"] = True
			current["crm_tables"] = {
				dt: {
					"schema": self.schema(),
					"rows": [{"name": "manual-" + dt}],
					"original_columns": ["name"],
				}
				for dt in crm_fields
			}
			current["metadata"]["scope"]["Stock Entry Type"] = []
			current["metadata"]["outside_rows"]["Stock Entry Type"] = [
				{"name": "Historical manual type", "purpose": "Material Transfer", "creation": "original"}
			]
			current["metadata"]["outside"]["Stock Entry Type"] = module.digest(
				current["metadata"]["outside_rows"]["Stock Entry Type"]
			)
			current["audit"]["crm_new_columns"] = {}
			for dt, table in current["crm_tables"].items():
				current["audit"]["schemas"][dt] = table["schema"]
				current["audit"]["tables"][dt] = module.digest(table["rows"])
			current["audit"]["tables"]["Stock Entry Type"] = module.digest(
				current["metadata"]["outside_rows"]["Stock Entry Type"]
			)
			before = copy.deepcopy(current)
			contract.update(crm_only=True, crm_fields=crm_fields, source_custom_fields={})
			plan["scope"] = copy.deepcopy(current["metadata"]["scope"])
			plan["scope"]["Custom Field"] = [
				dict(field, name=dt + "-" + key, dt=dt)
				for dt, entries in crm_fields.items()
				for key, field in entries.items()
			]
			plan["scope"]["Stock Entry Type"] = [
				{
					"name": module.CRM_STOCK_TYPE,
					"purpose": "Material Receipt",
					"is_standard": 0,
					"creation": "candidate",
				}
			]
		events, control = [], {"crash": crash, "added": 0, "nonnull": False}

		class Field(dict):
			def __getattr__(self, name):
				try:
					return self[name]
				except KeyError:
					raise AttributeError(name) from None

			__setattr__ = dict.__setitem__

		meta = types.SimpleNamespace(fields=[Field(field) for field in fields.values()])

		def schema(name):
			return copy.deepcopy(
				current["crm_tables"][name]["schema"]
				if crm_only and name in crm_fields
				else current["oa"]["schema"]
				if name == "OA Purchase Request"
				else current["je"]["schema"]
			)

		def native_sql(name, wanted):
			if name != "OA Purchase Request" and name not in crm_fields:
				return []
			result = []
			for field in wanted.fields:
				if field.fieldname not in schema(name)["columns"]:
					kind = {
						"Data": "varchar(140)",
						"Link": "varchar(140)",
						"Long Text": "longtext",
						"Small Text": "text",
						"Check": "tinyint(4) NOT NULL DEFAULT 0",
						"Datetime": "datetime(6)",
						"Float": "decimal(21,9) NOT NULL DEFAULT 0.0",
					}[field.fieldtype]
					result.append(f"ALTER TABLE `tab{name}` ADD COLUMN `{field.fieldname}` {kind}")
			if (
				any(
					field.fieldname == "custom_purchase_source_id" and field.get("unique")
					for field in wanted.fields
				)
				and "custom_purchase_source_id" not in current["oa"]["schema"]["indexes"]
			):
				result.append(
					"ALTER TABLE `tabOA Purchase Request` ADD UNIQUE INDEX IF NOT EXISTS custom_purchase_source_id (`custom_purchase_source_id`)"
				)
			return result

		def ddl(query, **kwargs):
			stored = self.module().DDLReceipt.load(path)
			self.assertEqual(stored.state["steps"][-1]["status"], "pending")
			self.assertEqual(stored.state["steps"][-1]["sql"], query)
			events.append(query)
			dt = query.split("`tab", 1)[1].split("`", 1)[0]
			table = current["crm_tables"][dt] if crm_only else current["oa"]
			columns, indexes = table["schema"]["columns"], table["schema"]["indexes"]
			if " ADD COLUMN " in query:
				key = query.split(" ADD COLUMN `")[1].split("`")[0]
				columns[key] = (
					module._crm_column(crm_fields[dt][key], len(columns))
					if crm_only
					else module._source_column(fields[key], len(columns))
				)
			elif " ADD UNIQUE INDEX " in query:
				indexes["custom_purchase_source_id"] = module._source_index()
			elif " DROP COLUMN " in query:
				key = query.rsplit("`", 2)[1]
				self.assertEqual(
					columns[key]["position"],
					max(value.get("position", 0) for value in columns.values()),
					"Reverse native append order prevents ordinal drift",
				)
				columns.pop(key)
				if key == "custom_purchase_source_id":
					indexes.pop(key, None)
			else:
				self.fail("DDL escaped narrow OA scope: " + query)
			if " ADD " in query:
				control["added"] += 1
				if control["crash"] == control["added"]:
					raise RuntimeError("crash after native autocommit")

		def write_scope(old, wanted):
			current["metadata"]["scope"] = copy.deepcopy(wanted)

		fake = types.SimpleNamespace(
			conf=types.SimpleNamespace(maintenance_mode=1),
			get_meta=lambda name, **kw: types.SimpleNamespace(
				fields=[Field(field) for field in crm_fields[name].values()]
			)
			if name in crm_fields
			else meta
			if name == "OA Purchase Request"
			else types.SimpleNamespace(fields=[]),
			clear_cache=lambda **kw: None,
			scrub=lambda name: name.lower().replace(" ", "_"),
		)
		fake.db = types.SimpleNamespace(
			sql=lambda *a, **kw: [[int(control["nonnull"])]],
			commit=lambda: events.append("commit"),
			rollback=lambda: None,
			sql_ddl=ddl,
		)
		fake.db.updatedb = lambda name, wanted: [fake.db.sql_ddl(query) for query in native_sql(name, wanted)]

		def capture_state(**kwargs):
			current["audit"]["oa_new_columns"] = {
				key: int(control["nonnull"])
				for key in current["oa"]["schema"]["columns"]
				if key not in before["oa"]["schema"]["columns"]
			}
			if crm_only:
				current["audit"]["crm_new_columns"] = {
					dt + "/" + key: int(control["nonnull"])
					for dt, table in current["crm_tables"].items()
					for key in set(table["schema"]["columns"])
					- set(before["crm_tables"][dt]["schema"]["columns"])
				}
				current["audit"]["tables"]["Stock Entry Type"] = module.digest(
					sorted(
						current["metadata"]["scope"]["Stock Entry Type"]
						+ current["metadata"]["outside_rows"]["Stock Entry Type"],
						key=lambda row: row["name"],
					)
				)
			return copy.deepcopy(current)

		audit = types.SimpleNamespace(capture_joint_state=capture_state, table_schema=schema)
		stack = __import__("contextlib").ExitStack()
		self.addCleanup(stack.close)
		stack.enter_context(
			patch.dict(
				sys.modules,
				{
					"frappe": fake,
					"frappe.model.meta": types.SimpleNamespace(Meta=object),
					"frappe.utils": types.SimpleNamespace(now_datetime=lambda: "2026-10-06"),
					"audit_unified_purchase": audit,
				},
			)
		)
		stack.enter_context(
			patch.object(sys.modules["joint_release_guards"], "verified_quiescence", return_value=True)
		)
		stack.enter_context(
			patch.object(module, "load_joint_contract", side_effect=lambda **kwargs: copy.deepcopy(contract))
		)
		stack.enter_context(patch.object(module, "_joint_plan", return_value=plan))
		stack.enter_context(patch.object(module, "_native_schema_sql", side_effect=native_sql))
		stack.enter_context(patch.object(module, "_write_scope", side_effect=write_scope))
		stack.enter_context(
			patch.object(
				module, "capture_joint_metadata", side_effect=lambda **kw: copy.deepcopy(current["metadata"])
			)
		)
		stack.enter_context(
			patch.object(module, "_desired_navigation", side_effect=lambda scope, **kw: scope)
		)
		return before, current, events, control

	def test_crm_adapter_reuses_receipts_preserves_manual_rows_and_repeats_without_writes(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			before, current, events, _control = self.native_field_boundary(module, path, crm_only=True)
			result = module.apply_joint_metadata("a" * 40, path, crm_only=True)
			self.assertEqual(result["ddl_boundaries"], 19)
			self.assertEqual(current["metadata"]["outside_rows"], before["metadata"]["outside_rows"])
			first = path.read_bytes()
			events.clear()
			self.assertTrue(module.apply_joint_metadata("a" * 40, path, crm_only=True)["unchanged"])
			self.assertEqual(events, [])
			self.assertEqual(first, path.read_bytes())
			stored = self.module().DDLReceipt.load(path).state
			old, new = copy.deepcopy(before["audit"]), copy.deepcopy(current["audit"])
			old.update(
				joint_metadata=before["metadata"], approved_sources_after=stored["contract"]["sources_after"]
			)
			new["joint_metadata"] = current["metadata"]
			module.verify_joint_audit_delta(old, new, stored)
			module.restore_joint_metadata(path)
			self.assertEqual(current, before)

	def test_crm_each_pending_native_column_is_reversible_until_resume_and_nondefault_data_holds(self):
		for crash in range(1, 20):
			with self.subTest(crash=crash), tempfile.TemporaryDirectory() as directory:
				module = self.metadata_module()
				path = Path(directory) / "receipt.json"
				before, current, _events, control = self.native_field_boundary(
					module, path, crash=crash, crm_only=True
				)
				with self.assertRaisesRegex(RuntimeError, "autocommit"):
					module.apply_joint_metadata("a" * 40, path, crm_only=True)
				if crash == 1:
					control["nonnull"] = True
					with self.assertRaises(AssertionError):
						module.restore_joint_metadata(path)
					control["nonnull"] = False
					marker = path.with_suffix(".resume.json")
					marker.write_text("first writer")
					with self.assertRaisesRegex(AssertionError, "forward-only"):
						module.restore_joint_metadata(path)
					marker.unlink()
				module.restore_joint_metadata(path)
				self.assertEqual(current, before)

	def test_contract_oa_column_intents_and_unique_index_are_durable_and_second_apply_is_idle(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			before, current, events, _ = self.native_field_boundary(module, path)
			result = module.apply_joint_metadata("a" * 40, path)
			self.assertEqual(result["ddl_boundaries"], len(module.SOURCE_FIELD_ORDER) + 1)
			self.assertEqual(current["models"], before["models"])
			self.assertEqual(current["operating_singles"], before["operating_singles"])
			first = path.read_bytes()
			events.clear()
			self.assertTrue(module.apply_joint_metadata("a" * 40, path)["unchanged"])
			self.assertEqual(events, [])
			self.assertEqual(path.read_bytes(), first)
			self.assertTrue(module.restore_joint_metadata(path)["restored"])
			self.assertEqual(current, before)

	def test_each_interrupted_oa_autocommit_rolls_back_only_new_null_columns_and_job(self):
		for crash in range(1, len(self.metadata_module().SOURCE_FIELD_ORDER) + 2):
			with self.subTest(crash=crash), tempfile.TemporaryDirectory() as directory:
				module = self.metadata_module()
				path = Path(directory) / "receipt.json"
				before, current, _events, control = self.native_field_boundary(module, path, crash=crash)
				with self.assertRaisesRegex(RuntimeError, "autocommit"):
					module.apply_joint_metadata("a" * 40, path)
				self.assertEqual(self.module().DDLReceipt.load(path).state["steps"][-1]["status"], "pending")
				control["crash"] = None
				self.assertTrue(module.restore_joint_metadata(path, candidate_sha="a" * 40)["restored"])
				self.assertEqual(current, before)

	def test_fulfilment_index_contract_is_exact_and_pending_receipt_rejects_extra_indexes(self):
		module = self.metadata_module()
		self.assertIn("Purchase Fulfilment Link", module.JOINT_MODELS)
		schema = self.schema()
		schema["columns"].update(
			external_order=module._je_column(1),
			internal_order=module._je_column(2),
			active={"nullable": "NO"},
		)
		indexes = module._fulfilment_indexes(schema)
		self.assertEqual(set(indexes), {"fulfilment_external_active", "fulfilment_internal_active"})
		self.assertEqual(
			[row["column"] for row in indexes["fulfilment_external_active"]], ["external_order", "active"]
		)
		self.assertEqual([row["nullable"] for row in indexes["fulfilment_external_active"]], ["YES", ""])
		for rows in indexes.values():
			self.assertTrue(all(row["unique"] == 0 and row["prefix"] is None for row in rows))
		with tempfile.TemporaryDirectory() as directory:
			before = {
				"metadata": {"scope": {}},
				"je": {"schema": self.schema()},
				"models": {"Purchase Fulfilment Link": {"schema": None}},
			}
			receipt = self.module().DDLReceipt.create(
				Path(directory) / "receipt.json",
				{"candidate_sha": "a" * 40, "contract_sha256": "b" * 64},
				before,
				{},
			)
			receipt.plan("model-create", None, schema, kind="ddl", doctype="Purchase Fulfilment Link")
			receipt.complete("model-create", schema)
			indexed = copy.deepcopy(schema)
			indexed["indexes"]["fulfilment_external_active"] = indexes["fulfilment_external_active"]
			receipt.plan("model-index", schema, indexed, kind="ddl", doctype="Purchase Fulfilment Link")
			for actual in (schema, indexed):
				current = copy.deepcopy(before)
				current["models"]["Purchase Fulfilment Link"]["schema"] = actual
				module._assert_recorded_rollback_state(receipt, current)
			current["models"]["Purchase Fulfilment Link"]["schema"] = copy.deepcopy(indexed)
			current["models"]["Purchase Fulfilment Link"]["schema"]["indexes"]["unapproved"] = []
			with self.assertRaises(AssertionError):
				module._assert_recorded_rollback_state(receipt, current)

	def test_full_joint_final_gate_allows_only_receipted_oa_schema_with_old_rows_and_outside_metadata(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			before, current, _, _ = self.native_field_boundary(module, path)
			module.apply_joint_metadata("a" * 40, path)
			receipt = self.module().DDLReceipt.load(path).state
			old, new = copy.deepcopy(before["audit"]), copy.deepcopy(current["audit"])
			old.update(
				joint_metadata=before["metadata"], approved_sources_after=receipt["contract"]["sources_after"]
			)
			new["joint_metadata"] = copy.deepcopy(current["metadata"])
			module.verify_joint_audit_delta(old, new, receipt)

	def test_final_gate_rejects_raw_active_data_and_fresh_outside_or_original_oa_drift(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			before, current, _, _ = self.native_field_boundary(module, path)
			module.apply_joint_metadata("a" * 40, path)
			receipt = self.module().DDLReceipt.load(path).state
			old, new = copy.deepcopy(before["audit"]), copy.deepcopy(current["audit"])
			old.update(
				joint_metadata=before["metadata"], approved_sources_after=receipt["contract"]["sources_after"]
			)
			new["joint_metadata"] = copy.deepcopy(current["metadata"])
			for drift in (
				"oa-row",
				"oa-hash",
				"oa-new-nonnull",
				"oa-column",
				"oa-index",
				"operating-row",
				"operating-hash",
				"operating-single",
				"outside-po-data",
				"sync",
			):
				with self.subTest(drift=drift):
					bad, native = copy.deepcopy(new), copy.deepcopy(receipt)
					if drift == "oa-row":
						native["after"]["oa"]["rows"][0]["manual"] = "changed"
					elif drift == "oa-hash":
						bad["tables"]["OA Purchase Request"] = module.digest([])
					elif drift == "oa-new-nonnull":
						bad["oa_new_columns"]["custom_purchase_source_json"] = 1
					elif drift in {"oa-column", "oa-index"}:
						kind, key = (
							("columns", "currency")
							if drift == "oa-column"
							else ("indexes", "custom_purchase_source_id")
						)
						value = {} if drift == "oa-column" else [dict(module._source_index()[0], prefix=40)]
						bad["schemas"][module.OA_DOCTYPE][kind][key] = value
						native["after"]["oa"]["schema"][kind][key] = value
					elif drift == "operating-row":
						native["after"]["models"]["Operating Expense Source"]["rows"][-1][
							"original_evidence"
						] = '{"manual":1}'
					elif drift == "operating-hash":
						bad["operating_models"]["Operating Expense Source"]["rows"] = module.digest([])
					elif drift == "operating-single":
						native["after"]["operating_singles"][0]["value"] = "1"
					elif drift == "outside-po-data":
						bad["joint_metadata"]["outside_rows"]["Custom Field"][0]["fieldtype"] = "Link"
						native["after"]["metadata"] = copy.deepcopy(bad["joint_metadata"])
					else:
						bad["purchase_source_sync_enabled"] = True
					with self.assertRaises(AssertionError):
						module.verify_joint_audit_delta(copy.deepcopy(old), bad, native)

	def test_rollback_refuses_new_nonnull_oa_evidence_before_any_destructive_ddl(self):
		module = self.metadata_module()
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "receipt.json"
			_, _, events, control = self.native_field_boundary(module, path, crash=1)
			with self.assertRaises(RuntimeError):
				module.apply_joint_metadata("a" * 40, path)
			control.update(crash=None, nonnull=True)
			events.clear()
			with self.assertRaisesRegex(AssertionError, "non-NULL"):
				module.restore_joint_metadata(path)
			self.assertEqual(events, [])


class CombinedReleaseContractTests(unittest.TestCase):
	module = JointReleaseGuardTests.module
	metadata_module = JointReleaseGuardTests.metadata_module

	def test_native_only_scope_keeps_optional_metadata_and_old_jobs_outside(self):
		module = self.metadata_module()
		import inspect

		self.assertIn("native_only", inspect.signature(module.capture_joint_metadata).parameters)
		fake = types.SimpleNamespace(
			get_app_path=lambda app, name: str(ROOT / app / name),
			get_meta=lambda dt, **kw: types.SimpleNamespace(fields=[]),
		)
		with patch.dict(sys.modules, {"frappe": fake}):
			native = module._native_reversal_contract()
		rows = {
			dt: []
			for dt in (
				"DocType",
				"Custom Field",
				"Page",
				"Workspace",
				"Workspace Sidebar",
				"Scheduled Job Type",
				"Property Setter",
				"Custom DocPerm",
			)
		}
		rows["Custom Field"] = [
			{"name": dt + "-" + native["fieldname"], "dt": dt, "fieldname": native["fieldname"]}
			for dt in native["targets"]
		] + [
			{
				"name": "Journal Entry-" + module.CUSTOM_FIELD_ORDER[0],
				"dt": "Journal Entry",
				"fieldname": module.CUSTOM_FIELD_ORDER[0],
			}
		]
		rows["DocType"] = [{"name": name} for name in module.JOINT_MODELS]
		rows["Workspace"] = [{"name": "Buying", "custom": "原始字节"}]
		rows["Scheduled Job Type"] = [
			{"name": "native-" + str(i), "method": method}
			for i, method in enumerate(module.SCHEDULED_METHODS)
		]
		with (
			patch.dict(sys.modules, {"frappe": fake}),
			patch.object(module, "_rows", side_effect=lambda dt: copy.deepcopy(rows[dt])),
		):
			result = module.capture_joint_metadata(native_only=True)
		self.assertEqual(len(result["scope"]["Custom Field"]), 6)
		self.assertEqual(result["scope"]["Scheduled Job Type"], [rows["Scheduled Job Type"][-1]])
		for dt in ("DocType", "Page", "Workspace", "Workspace Sidebar"):
			self.assertEqual(result["scope"][dt], [])
			self.assertEqual(result["outside_rows"][dt], rows[dt])
		self.assertEqual(result["outside_rows"]["Scheduled Job Type"], rows["Scheduled Job Type"][:2])
		before = {
			"metadata": {"scope": {dt: [] for dt in rows}},
			"je": {"schema": {"columns": {}, "indexes": {}}},
			"models": {},
			"operating_singles": [],
		}
		definitions = {
			row["name"]: {"source": dict(row, doctype="Custom Field"), "native": {"Custom Field": [row]}}
			for row in rows["Custom Field"][:6]
		}
		contract = {
			"native_only": True,
			"native_reversal": native,
			"definitions": definitions,
			"custom_fields": {},
			"model_schemas": {},
			"native_metadata_schemas": {"DocField": {"columns": {}}},
		}
		fake.db = types.SimpleNamespace(sql=lambda *a, **kw: [], exists=lambda *a: True)
		with (
			patch.dict(
				sys.modules,
				{
					"frappe": fake,
					"frappe.model.meta": types.SimpleNamespace(Meta=object),
					"audit_unified_purchase": types.SimpleNamespace(table_schema=None),
				},
			),
			patch.object(
				module,
				"_native_rows",
				side_effect=lambda source, **kw: {
					"Custom Field": [{k: v for k, v in source.items() if k != "doctype"}]
				},
			),
			patch.object(module, "_native_reversal_plan", return_value={}),
			patch.object(
				module, "_desired_navigation", side_effect=AssertionError("Native-only touched navigation")
			),
		):
			plan = module._joint_plan(before, contract, when="frozen", seed="frozen", require_quiescent=False)
		self.assertEqual([row["name"] for row in plan["scope"]["Custom Field"]], sorted(definitions))

	def test_native_only_rollback_uses_shared_first_writer_marker(self):
		module, guard = self.metadata_module(), self.module()
		fake = types.SimpleNamespace(conf=types.SimpleNamespace(maintenance_mode=1))
		with tempfile.TemporaryDirectory() as directory:
			shared = Path(directory) / "main.resume.json"
			guard.record_resume(
				shared, {"candidate_sha": "a" * 40, "image_id": "sha256:" + "b" * 64}, "candidate-serving"
			)
			with (
				patch.dict(
					sys.modules,
					{"frappe": fake, "audit_unified_purchase": types.SimpleNamespace(table_schema=None)},
				),
				patch.dict(os.environ, {"DEEPLINKERP_RELEASE_RESUME_RECEIPT": str(shared)}),
				patch("joint_release_guards.verified_quiescence", return_value=True),
				patch(
					"joint_release_guards.DDLReceipt.load",
					side_effect=AssertionError("Secondary receipt was loaded before the shared marker gate"),
				),
			):
				with self.assertRaisesRegex(AssertionError, "forward|HOLD"):
					module.restore_joint_metadata(Path(directory) / "secondary.json")

	def test_twelfth_source_field_reuses_visible_readonly_native_text(self):
		module = self.metadata_module()
		fake = types.SimpleNamespace(get_app_path=lambda app, name: str(ROOT / app / name))
		with patch.dict(sys.modules, {"frappe": fake}):
			fields = module._source_custom_fields()
		self.assertEqual(len(fields), 13)
		field = fields["custom_purchase_pending_reason"]
		self.assertEqual(
			(
				field["fieldtype"],
				field.get("hidden", 0),
				field["read_only"],
				field["no_copy"],
				field.get("permlevel", 0),
			),
			("Small Text", 0, 1, 1, 0),
		)
		self.assertEqual(module._source_column(field, 20)["type"], "text")
		module._validate_oa_ddl(
			"ALTER TABLE `tabOA Purchase Request` ADD COLUMN `custom_purchase_pending_reason` text",
			{field["fieldname"]},
			fields,
		)

	def test_native_reversal_contract_is_separate_from_drop_table_models(self):
		module = self.metadata_module()
		self.assertTrue(
			hasattr(module, "_native_reversal_contract"), "Native contract must reuse the existing installer"
		)
		fake = types.SimpleNamespace(get_app_path=lambda app, name: str(ROOT / app / name))
		with patch.dict(sys.modules, {"frappe": fake}):
			contract = module._native_reversal_contract()
		self.assertEqual(
			set(contract["tables"]),
			{
				"Bin",
				"Purchase Order",
				"Purchase Receipt",
				"Purchase Invoice",
				"Payment Entry",
				"Repost Item Valuation",
				"Integration Request",
			},
		)
		self.assertFalse(set(contract["tables"]) & set(module.JOINT_MODELS))
		self.assertEqual(contract["definition"]["options"], "Integration Request")
		self.assertEqual(
			contract["activity_index_columns"],
			["integration_request_service", contract["activity_column"], "name"],
		)
		self.assertIn("'Completed'", contract["activity_expression"])
		self.assertEqual(contract["recover_method"], module.REVERSAL_METHOD)

	def test_first_resume_marker_is_durable_idempotent_and_blocks_rollback(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "assert_pre_resume"), "Pre-resume rollback guard required")
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "resume.json"
			guard.assert_pre_resume(path)
			with patch.object(
				guard.DDLReceipt, "_sync_directory", wraps=guard.DDLReceipt._sync_directory
			) as sync:
				guard.record_resume(
					path, {"candidate_sha": "a" * 40, "image_id": "sha256:" + "b" * 64}, "candidate-web"
				)
				sync.assert_called_once_with(path.parent)
			first = path.read_bytes()
			guard.record_resume(
				path, {"candidate_sha": "a" * 40, "image_id": "sha256:" + "b" * 64}, "candidate-web"
			)
			self.assertEqual(path.read_bytes(), first)
			for corrupt in (False, True):
				with self.subTest(corrupt=corrupt):
					if corrupt:
						path.write_text("broken")
					with self.assertRaisesRegex(AssertionError, "forward|HOLD"):
						guard.assert_pre_resume(path)

	def test_budget_uses_actual_same_filesystem_sum_and_refuses_unknown(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "filesystem_budget"), "Actual filesystem budget required")
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory)
			with patch.object(
				guard.os, "statvfs", return_value=types.SimpleNamespace(f_bavail=10, f_frsize=10)
			):
				self.assertEqual(
					guard.filesystem_budget({"extract": (path, 20), "build": (path, 30)}, reserve_bytes=10)[
						0
					]["required_bytes"],
					60,
				)
				with self.assertRaisesRegex(AssertionError, "space"):
					guard.filesystem_budget({"extract": (path, 60), "backup": (path, 50)}, reserve_bytes=0)
			for amount in (None, 0, -1):
				with self.subTest(amount=amount), self.assertRaises(AssertionError):
					guard.filesystem_budget({"backup": (path, amount)})

	@contextlib.contextmanager
	def shared_budget_boundary(self, directory, filesystem):
		guard = self.module()
		archive = Path(directory) / "candidate.tar.gz"
		with tarfile.open(archive, "w:gz") as output:
			output.add(ROOT / "deploy/production/joint_release_guards.py", arcname="guard.py")
		source = "/var/lib/docker/volumes/frappe_docker_sites/_data"
		image_id = "sha256:" + "a" * 64
		probe_calls = []

		def host(argv):
			if argv[:3] == ["docker", "exec", "-e"]:
				probe_calls.append(argv[-1])
				return json.dumps(
					{"database_bytes": 10, "attachment_bytes": 20, "backup_filesystem": filesystem}
				)
			if argv[:3] == ["docker", "image", "inspect"]:
				return json.dumps([{"Id": image_id, "Size": 30}])
			if argv[:2] == ["docker", "info"]:
				return json.dumps(directory)
			raise AssertionError("Unexpected host operation: " + str(argv))

		original_resolve = Path.resolve

		def resolve(path, *args, **kwargs):
			if str(path).startswith("/var/lib/docker/volumes/"):
				raise PermissionError("/var/lib/docker/volumes")
			return original_resolve(path, *args, **kwargs)

		with (
			patch.object(
				guard,
				"_container_inspect",
				return_value={
					"Mounts": [
						{"Type": "volume", "Source": source, "Destination": "/home/frappe/frappe-bench/sites"}
					]
				},
			),
			patch.object(guard, "_host_call", side_effect=host),
			patch.object(Path, "resolve", autospec=True, side_effect=resolve),
		):
			yield guard, archive, image_id, source, probe_calls

	def test_shared_budget_reads_inaccessible_volume_capacity_in_container(self):
		with tempfile.TemporaryDirectory() as directory:
			filesystem = {"device": os.stat(directory).st_dev, "available_bytes": 100 * 1024**3}
			with self.shared_budget_boundary(directory, filesystem) as (
				guard,
				archive,
				image_id,
				_source,
				probes,
			):
				result = guard.release_space_budget([archive], image_id)
			self.assertEqual(len(result["filesystems"]), 1)
			entry = result["filesystems"][0]
			self.assertEqual(entry["operations"]["full_with_attachments_backup"], 160)
			self.assertEqual(
				entry["required_bytes"], 2 * 1024**3 + 4 * result["expanded_archive_bytes"] + 60 + 160
			)
			self.assertIn("os.statvfs(", probes[0])
			self.assertIn("os.stat(", probes[0])

	def test_shared_budget_keeps_separate_volume_capacity_and_rejects_shortage(self):
		with tempfile.TemporaryDirectory() as directory:
			device = os.stat(directory).st_dev + 1
			for available in (3 * 1024**3, 100):
				with (
					self.subTest(available=available),
					self.shared_budget_boundary(
						directory, {"device": device, "available_bytes": available}
					) as (guard, archive, image_id, source, _),
				):
					if available == 100:
						with self.assertRaisesRegex(AssertionError, "Insufficient filesystem space"):
							guard.release_space_budget([archive], image_id)
					else:
						result = guard.release_space_budget([archive], image_id)
						entry = next(row for row in result["filesystems"] if row["device"] == device)
						self.assertEqual(entry["path"], source)
						self.assertEqual(entry["available_bytes"], available)
						self.assertEqual(entry["required_bytes"], 2 * 1024**3 + 160)
						self.assertEqual(len(result["filesystems"]), 2)

	def test_shared_budget_refuses_unknown_volume_capacity(self):
		with tempfile.TemporaryDirectory() as directory:
			cases = [{}, {"device": None, "available_bytes": 3 * 1024**3}] + [
				{"device": 1, "available_bytes": value} for value in (None, 0, -1)
			]
			for filesystem in cases:
				with (
					self.subTest(filesystem=filesystem),
					self.shared_budget_boundary(directory, filesystem) as (guard, archive, image_id, _, _),
				):
					with self.assertRaisesRegex(AssertionError, "Unknown measured filesystem"):
						guard.release_space_budget([archive], image_id)

	def test_raw_rq_snapshot_preserves_queue_order_without_native_cleanup_calls(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "raw_rq_snapshot"), "Read-only raw RQ inventory required")

		class Redis:
			worker = None
			historical = False
			orphan_queue = False
			orphan_terminal = False
			clock_reads = 0
			pipeline_calls = None

			def time(self):
				self.clock_reads += 1
				return 1601, self.clock_reads

			def pttl(self, key):
				return 600000 if self.type(key) == b"hash" else -2

			def pipeline(self, *, transaction):
				assert transaction is True
				redis = self

				class Pipeline:
					def __init__(self):
						self.commands = []

					def __enter__(self):
						return self

					def __exit__(self, *args):
						pass

					def __getattr__(self, name):
						assert name in {"hstrlen", "type", "pttl", "hexists", "hmget"}, (
							"Unexpected Redis write or native cleanup"
						)

						def queue(*args):
							self.commands.append((name, args))
							return self

						return queue

					def execute(self):
						if redis.pipeline_calls is None:
							redis.pipeline_calls = []
						redis.pipeline_calls.append(list(self.commands))
						result = [getattr(redis, name)(*args) for name, args in self.commands]
						self.commands = []
						return result

				return Pipeline()

			def scan(self, cursor, **kwargs):
				return 0, [b"rq:queues", b"rq:workers", b"rq:queue:bench:short", b"rq:job:queued"] + (
					[b"rq:worker:old"] if self.worker is not None else []
				) + ([b"rq:queue:unknown"] if self.orphan_queue else []) + (
					[b"rq:finished:bench:orphan"] if self.orphan_terminal else []
				)

			def type(self, key):
				return (
					b"set"
					if key in {"rq:queues", "rq:workers"}
					else b"list"
					if key == "rq:queue:bench:short" or (key == "rq:queue:unknown" and self.orphan_queue)
					else b"zset"
					if (self.historical and key == "rq:finished:bench:short")
					or (self.orphan_terminal and key == "rq:finished:bench:orphan")
					else b"hash"
					if key == "rq:job:queued" or (key == "rq:worker:old" and self.worker is not None)
					else b"none"
				)

			def scard(self, key):
				return len(self.smembers(key))

			def smembers(self, key):
				return {b"rq:queue:bench:short"} if key == "rq:queues" else set()

			def llen(self, key):
				return (
					2
					if key == "rq:queue:bench:short"
					else int(self.orphan_queue and key == "rq:queue:unknown")
				)

			def lrange(self, key, *args):
				return (
					[b"queued", b"queued"]
					if key == "rq:queue:bench:short"
					else [b"deeplinkerp.com||orphan"]
					if key == "rq:queue:unknown" and self.orphan_queue
					else []
				)

			def zcard(self, key):
				return int(self.type(key) == b"zset")

			def zrange(self, key, *args, **kwargs):
				return [(b"old-finished", 1)] if self.type(key) == b"zset" else []

			def hlen(self, key):
				return 4

			def hstrlen(self, key, field):
				return 4

			def hmget(self, key, fields):
				return [{"status": b"queued", "origin": b"bench:short"}.get(field) for field in fields]

			def hexists(self, key, field):
				return self.type(key) == b"hash"

			def hkeys(self, key):
				return list(self.worker)

			def hgetall(self, key):
				return self.worker

		snapshot = guard.raw_rq_snapshot(Redis())
		self.assertEqual(snapshot["queues"]["bench:short"], ["queued", "queued"])
		self.assertEqual(snapshot["workers"], {})
		self.assertEqual(snapshot["jobs"]["queued"]["status"], "queued")
		historical = Redis()
		historical.historical = True
		with self.assertRaisesRegex(AssertionError, "missing"):
			guard.raw_rq_snapshot(historical)
		observed = guard.raw_rq_snapshot(historical, main_only=True)
		self.assertEqual(observed["historical_orphans"], {"finished:bench:short": [["old-finished", 1]]})
		self.assertEqual(
			observed["job_presence"]["old-finished"], {"hash_exists": False, "data_exists": False, "pttl": -2}
		)
		self.assertEqual(observed["job_presence"]["queued"]["pttl"], 600000)
		self.assertEqual(historical.clock_reads, 2)
		self.assertLess(observed["observation"]["started_at"], observed["observation"]["finished_at"])
		self.assertEqual(len(historical.pipeline_calls), 2)
		self.assertTrue(
			all(
				"data" not in args[1]
				for batch in historical.pipeline_calls
				for name, args in batch
				if name == "hmget"
			)
		)
		self.assertTrue(historical.historical)
		self.assertIn(
			"historical_evidence",
			guard.raw_rq_snapshot.__code__.co_varnames,
			"Shared drain must retain complete terminal evidence",
		)
		shared = guard.raw_rq_snapshot(historical, historical_evidence=True)
		self.assertEqual(shared["queues"], observed["queues"])
		self.assertEqual(shared["historical_orphans"], observed["historical_orphans"])
		historical.orphan_terminal = True
		with self.assertRaisesRegex(AssertionError, "Unknown/orphan RQ registry"):
			guard.raw_rq_snapshot(historical, historical_evidence=True)
		historical.orphan_terminal = False
		historical.orphan_queue = True
		with self.assertRaisesRegex(AssertionError, "Unknown|Orphan"):
			guard.raw_rq_snapshot(historical, main_only=True)
		redis = Redis()
		redis.worker = dict(
			pid="1", hostname="native", birth="2026-10-09T00:00:00Z", state="idle", queues="bench:short"
		)
		with self.assertRaisesRegex(AssertionError, "Orphan/stale"):
			guard.raw_rq_snapshot(redis)
		redis.worker["death"] = "2026-10-09T00:01:00Z"
		after = guard.raw_rq_snapshot(redis)
		before = copy.deepcopy(snapshot)
		before["workers"] = {
			"rq:worker:old": {key: value for key, value in redis.worker.items() if key != "death"}
		}
		guard.verify_rq_drain(before, after, {})
		after["tombstones"]["rq:worker:old"]["birth"] = "old-unmatched"
		with self.assertRaisesRegex(AssertionError, "identity"):
			guard.verify_rq_drain(before, after, {})

	def test_owned_build_cleanup_rejects_drift_shared_mount_or_asset_without_deleting(self):
		guard = self.module()
		for scenario in (
			"exact",
			"retired-exact",
			"retired-proof-drift",
			"retired-routing-broken",
			"retired-unproved",
			"main-exact",
			"main-helper-drift",
			"main-old-asset-drift",
			"extra-file",
			"changed-file",
			"extra-directory",
			"hardlink",
			"special",
			"shared-mount",
			"asset-url",
			"asset-origin",
			"asset-body",
			"redis-pre",
			"redis-post",
			"post-health",
		):
			with (
				self.subTest(scenario=scenario),
				tempfile.TemporaryDirectory(prefix="unified-purchase-build.", dir="/tmp") as build_name,
				tempfile.TemporaryDirectory() as evidence_name,
			):
				build, evidence = Path(build_name), Path(evidence_name)
				(build / "release-source-manifest.json").write_bytes(b"{}")
				(build / "raw.js").write_bytes(b"raw")
				files = {item.name: hashlib.sha256(item.read_bytes()).hexdigest() for item in build.iterdir()}
				stats = build.stat()
				image = "sha256:" + "b" * 64
				owned = {
					"path": str(build),
					"identity": [stats.st_dev, stats.st_ino, stats.st_uid],
					"files": files,
					"directories": [],
					"manifest_sha256": files["release-source-manifest.json"],
					"max_bytes": 100,
					"candidate_sha": "a" * 40,
					"image_id": image,
					"rollback_image_id": "sha256:" + "c" * 64,
					"raw_assets": {"/assets/raw.js?v=1": files["raw.js"]},
				}
				if scenario.startswith("main-"):
					owned.update(
						lane="main-only",
						main_helper_sha256=hashlib.sha256(b"frozen").hexdigest(),
						old_raw_assets=owned["raw_assets"],
					)
					(evidence / "main_site_lane.py").write_bytes(
						b"drift" if scenario == "main-helper-drift" else b"frozen"
					)
				route = (
					"server { listen 8080; server_name "
					+ " ".join(guard.SHARED_SITES[1:])
					+ "; return 410; }\n"
				)
				(evidence / "retired-sites.conf").write_text(route)
				if scenario.startswith("retired-"):
					owned["active_sites"] = ["deeplinkerp.com"]
					if scenario != "retired-unproved":
						owned["retirement"] = {
							"active_sites": ["deeplinkerp.com"],
							"receipt_path": "/home/frappe/frappe-bench/sites/.deeplinkerp-retired-sites/2026-10-10/retirement-receipt.json",
							"sha256": "d" * 64,
							"receipt": {
								"nginx": {
									"container_path": "/etc/nginx/conf.d/retired-sites.conf",
									"sha256": hashlib.sha256(route.encode()).hexdigest(),
								}
							},
						}
				(evidence / "build-ownership.json").write_text(json.dumps(owned))
				accepted = {
					"browser_accepted": True,
					"candidate_sha": owned["candidate_sha"],
					"image_id": image,
					"loaded_assets": [
						{
							"url": "https://deeplinkerp.com/assets/raw.js?v="
							+ ("0" if scenario == "asset-url" else "1"),
							"body_sha256": "d" * 64 if scenario == "asset-body" else files["raw.js"],
						}
					],
				}
				if scenario == "asset-origin":
					accepted["loaded_assets"][0]["url"] = "http://localhost/assets/raw.js?v=1"
				(evidence / "acceptance.json").write_text(json.dumps(accepted))
				if scenario == "extra-file":
					(build / "not-this-release.txt").write_text("keep")
				if scenario == "changed-file":
					(build / "raw.js").write_text("new")
				if scenario == "extra-directory":
					(build / "unowned").mkdir()
				if scenario == "hardlink":
					os.link(build / "raw.js", evidence / "shared.js")
				if scenario == "special":
					os.mkfifo(build / "unowned-pipe")
				calls = []

				def host_call(args):
					calls.append(args)
					if "--retirement-proof" in args:
						proof = copy.deepcopy(owned["retirement"])
						if scenario == "retired-proof-drift":
							proof["sha256"] = "e" * 64
						return json.dumps(proof)
					if "nginx" in args:
						return "# configuration file /etc/nginx/conf.d/retired-sites.conf:\n" + route
					if args[0] == "curl" and "%{http_code}" in args:
						return "200" if scenario == "retired-routing-broken" else "410"
					if "main_site_lane.py" in args[1]:
						return json.dumps({"main_running": True, "rq_aof": True})
					if args == ["docker", "ps", "-aq"]:
						return "container-id"
					if args[:2] == ["docker", "inspect"]:
						return json.dumps(
							[{"Mounts": [{"Source": str(build.resolve())}]}]
							if scenario == "shared-mount"
							else [{"Mounts": []}]
						)
					if args[:3] == ["docker", "image", "inspect"]:
						return json.dumps([{"Id": args[-1]}])
					if args[:2] == ["docker", "run"]:
						return json.dumps(
							{
								"redis_ping": not (
									scenario == "redis-pre"
									or (scenario == "redis-post" and not build.exists())
								),
								"queues": {"bench:short": ["preserved"]},
								"workers": {},
								"executions": {},
								"jobs": {},
								"registries": {},
							}
						)
					return "pong"

				def inspect(service):
					self.assertFalse(
						scenario.startswith("main-"),
						"Main cleanup must not expect old six containers to run the candidate image",
					)
					mounts = [
						{"Destination": "/home/frappe/frappe-bench/sites", "Type": "volume", "Name": "sites"}
					]
					if scenario.startswith("retired-") and service == "frontend":
						mounts.append(
							{
								"Type": "bind",
								"Destination": "/etc/nginx/conf.d/retired-sites.conf",
								"Source": str(evidence / "retired-sites.conf"),
								"RW": False,
							}
						)
					return {
						"Image": image,
						"State": {"Running": not (scenario == "post-health" and not build.exists())},
						"Mounts": mounts,
						"HostConfig": {"NetworkMode": "release-net"},
					}

				def body(args, **kwargs):
					return types.SimpleNamespace(
						stdout=b"drift"
						if scenario == "main-old-asset-drift" and "https://akivision" in args[-1]
						else b"raw"
					)

				with (
					patch.object(guard, "_host_call", side_effect=host_call),
					patch.object(guard, "_container_inspect", side_effect=inspect),
					patch.object(guard.subprocess, "run", side_effect=body),
				):
					if scenario in {"exact", "main-exact", "retired-exact"}:
						result = guard.cleanup_owned_build(evidence, evidence / "acceptance.json")
						self.assertEqual(result["removed_bytes"], 5)
						if scenario in {"exact", "retired-exact"}:
							self.assertEqual(result["redis_rq"]["queues"], {"bench:short": ["preserved"]})
						else:
							self.assertTrue(result["redis_rq"]["rq_aof"])
						self.assertFalse(build.exists())
						if scenario == "retired-exact":
							self.assertFalse(
								any(
									call[0] == "curl"
									and "-fsS" in call
									and any(site in call[-1] for site in guard.SHARED_SITES[1:])
									for call in calls
								),
								"Retired hosts must not be tested as active sites",
							)
					elif scenario in {"post-health", "redis-post"}:
						with self.assertRaisesRegex(AssertionError, "forward HOLD"):
							guard.cleanup_owned_build(evidence, evidence / "acceptance.json")
						self.assertFalse(build.exists())
						self.assertEqual(
							guard.DDLReceipt.load(evidence / "cache-cleanup.json").state["status"], "applying"
						)
					else:
						with self.assertRaises(AssertionError):
							guard.cleanup_owned_build(evidence, evidence / "acceptance.json")
						self.assertTrue(build.exists())
					self.assertFalse(any("prune" in call or "rm" in call for call in calls))

	def test_native_generated_column_and_pointer_schema_keep_case_and_original_projection(self):
		module = self.metadata_module()
		self.assertTrue(hasattr(module, "_native_schema_additions"))
		fake = types.SimpleNamespace(get_app_path=lambda app, name: str(ROOT / app / name))
		with patch.dict(sys.modules, {"frappe": fake}):
			native = module._native_reversal_contract()
		schema = JointReleaseGuardTests.schema(self)
		schema["columns"]["name"] = module._je_column(0)
		for key in ("integration_request_service", "status", "request_description"):
			schema["columns"][key] = module._je_column(len(schema["columns"]))
		for dt in native["tables"]:
			with self.subTest(dt=dt):
				original = {
					"schema": copy.deepcopy(schema),
					"original_columns": list(schema["columns"]),
					"rows": [{"name": "original", "status": "Completed"}],
				}
				delta = module._native_schema_additions(original, native, dt)
				self.assertEqual(len(delta["columns"]), 1)
				self.assertEqual(len(delta["indexes"]), 1)
				self.assertEqual(original["schema"], schema)
				if dt == "Integration Request":
					column = delta["columns"][native["activity_column"]]
					self.assertEqual((column["type"], column["extra"]), ("tinyint(4)", "VIRTUAL GENERATED"))
					self.assertIn("'Completed'", column["expression"])
					self.assertEqual(
						[row["column"] for row in delta["indexes"][native["activity_index"]]],
						native["activity_index_columns"],
					)

	def test_main_scope_blocks_live_native_work_without_stopping_other_tenants(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "assert_main_rq_empty"), "Scoped native main drain is missing")
		base = {
			"queues": {"bench:short": []},
			"intermediate": {"bench:short": []},
			"registries": {},
			"workers": {},
			"jobs": {},
			"executions": {},
			"historical_orphans": {"rq:finished:bench:short": [["old-finished", 1]]},
		}
		base["queues"]["bench:short"] = ["akivision.deeplinkerp.com||accepted"]
		base["jobs"]["akivision.deeplinkerp.com||accepted"] = {"status": "queued"}
		before = copy.deepcopy(base)
		result = guard.assert_main_rq_empty(base)
		self.assertEqual(base, before)
		self.assertEqual(result["historical_orphans"], base["historical_orphans"])
		self.assertTrue(result["shared_strict_hold"])
		for status in ("finished", "failed", "canceled"):
			terminal = copy.deepcopy(base)
			job = "deeplinkerp.com||terminal"
			terminal["registries"][status + ":bench:short"] = [[job, 1]]
			terminal["jobs"][job] = {"status": status}
			with self.subTest(terminal_status=status):
				self.assertTrue(guard.assert_main_rq_empty(terminal)["main_empty"])
		for kind in ("queued", "intermediate", "wip", "deferred", "scheduled", "callback", "unknown"):
			with self.subTest(kind=kind):
				value = copy.deepcopy(base)
				job = "unknown-live" if kind == "unknown" else "deeplinkerp.com||accepted"
				if kind == "queued":
					value["queues"]["bench:short"].append(job)
				elif kind == "intermediate":
					value["intermediate"]["bench:short"].append(job)
				elif kind in {"wip", "deferred", "scheduled"}:
					value["registries"][kind + ":bench:short"] = [
						[job + (":execution" if kind == "wip" else ""), 1]
					]
				elif kind == "callback":
					value["workers"]["rq:worker:shared"] = {"current_job": job}
				else:
					value["jobs"][job] = {"status": "started"}
				with self.assertRaisesRegex(AssertionError, "main|Unknown"):
					guard.assert_main_rq_empty(value)

	def test_terminal_history_allows_only_observed_natural_expiry_or_cleanup(self):
		guard = self.module()
		self.assertTrue(
			hasattr(guard, "terminal_history_transition"), "Bounded terminal-history guard required"
		)
		registry = "finished:bench:short"
		for site in guard.SHARED_SITES:
			job = site + "||scheduled_job||fixture"
			before = {
				"queues": {"bench:short": []},
				"intermediate": {},
				"registries": {registry: [[job, 1600.0]]},
				"workers": {},
				"executions": {},
				"jobs": {
					job: {
						"origin": "bench:short",
						"status": "finished",
						"ended_at": "1970-01-01T00:16:40Z",
						"result_ttl": "600",
					}
				},
				"historical_orphans": {},
				"observation": {"started_at": 1590.0, "finished_at": 1590.01},
				"job_presence": {job: {"hash_exists": True, "data_exists": True, "pttl": 9990}},
			}
			after = copy.deepcopy(before)
			after.update(
				jobs={},
				historical_orphans={registry: [[job, 1600.0]]},
				observation={"started_at": 1601.0, "finished_at": 1601.01},
				job_presence={job: {"hash_exists": False, "data_exists": False, "pttl": -2}},
			)
			original = copy.deepcopy(before), copy.deepcopy(after)
			with self.subTest(site=site, case="expiry"):
				self.assertEqual(
					guard.terminal_history_transition(before, after),
					{"expired_jobs": [job], "cleaned_orphans": []},
				)
				self.assertEqual((before, after), original)
			cleaned = copy.deepcopy(after)
			cleaned.update(registries={registry: []}, historical_orphans={}, job_presence={})
			cleaned["observation"] = {"started_at": 1602.0, "finished_at": 1602.01}
			with self.subTest(site=site, case="cleanup"):
				self.assertEqual(
					guard.terminal_history_transition(after, cleaned),
					{"expired_jobs": [], "cleaned_orphans": [job]},
				)
				self.assertEqual(
					guard.terminal_history_transition(before, cleaned),
					{"expired_jobs": [job], "cleaned_orphans": []},
				)
			for identity in (job, "unknown-finished-history"):
				old = json.loads(json.dumps(before).replace(job, identity))
				for case in ("score", "requeued", "metadata"):
					new = copy.deepcopy(old)
					if case == "score":
						new["registries"][registry][0][1] = 1700.0
					elif case == "requeued":
						new["jobs"][identity]["status"] = "queued"
						new["queues"]["bench:short"] = [identity]
					else:
						new["jobs"][identity]["ended_at"] = "1970-01-01T00:16:41Z"
					with self.subTest(site=site, retained_identity=identity, case=case):
						if identity == job and site != guard.SHARED_SITES[0]:
							self.assertEqual(
								guard.terminal_history_transition(old, new),
								{"expired_jobs": [], "cleaned_orphans": []},
							)
							self.assertTrue(guard.assert_main_rq_empty(new)["main_empty"])
						else:
							with self.assertRaisesRegex(AssertionError, "terminal history changed"):
								guard.terminal_history_transition(old, new)
			for case in (
				"unknown",
				"unobserved",
				"unfinished",
				"no-ended",
				"no-ttl",
				"no-expiry",
				"premature",
				"score-drift",
				"orphan-score-drift",
				"orphan-extra-ref",
				"bad-score",
				"duplicate",
				"before-live",
				"after-live",
				"data-reappears",
				"revived",
			):
				old, new = copy.deepcopy(before), copy.deepcopy(after)
				if case == "unknown":
					old = json.loads(json.dumps(old).replace(job, "unknown-history"))
					new = json.loads(json.dumps(new).replace(job, "unknown-history"))
				elif case == "unobserved":
					old["jobs"] = {}
				elif case == "unfinished":
					old["jobs"][job]["status"] = "started"
				elif case == "no-ended":
					old["jobs"][job]["ended_at"] = None
				elif case == "no-ttl":
					old["jobs"][job]["result_ttl"] = "0"
				elif case == "no-expiry":
					old["job_presence"][job]["pttl"] = -1
				elif case == "premature":
					new["observation"]["started_at"] = 1599.0
				elif case == "score-drift":
					new["registries"][registry][0][1] = 1602.0
				elif case == "orphan-score-drift":
					new["historical_orphans"][registry][0][1] = 1602.0
				elif case == "orphan-extra-ref":
					new["registries"]["finished:bench:long"] = [[job, 1600.0]]
				elif case == "bad-score":
					old["registries"][registry][0][1] = float("nan")
				elif case == "duplicate":
					new["registries"][registry].append([job, 1600.0])
				elif case == "before-live":
					old["workers"] = {"worker": {"current_job": job}}
				elif case == "after-live":
					new["queues"]["bench:short"] = [job]
				elif case == "data-reappears":
					new["job_presence"][job]["hash_exists"] = True
				else:
					old = copy.deepcopy(after)
					new = copy.deepcopy(cleaned)
					new["jobs"] = {job: before["jobs"][job]}
				with (
					self.subTest(site=site, case=case),
					self.assertRaisesRegex(AssertionError, "history|History|terminal|Terminal|HOLD"),
				):
					guard.terminal_history_transition(old, new)
		static = copy.deepcopy(after)
		static = json.loads(json.dumps(static).replace(job, "unknown-static-history"))
		self.assertEqual(
			guard.terminal_history_transition(static, copy.deepcopy(static)),
			{"expired_jobs": [], "cleaned_orphans": []},
		)

	def test_main_seal_requires_fresh_all_host_auth_namespace_and_stopped_producer_proof(self):
		guard = self.module()
		self.assertTrue(
			hasattr(guard, "validate_main_seal"), "Real main auth/namespace seal receipt is missing"
		)
		state = {
			"identity": {"candidate_sha": "a" * 40},
			"status": "applied",
			"contract": {
				"old_user": "_old",
				"new_user": "dlp_main_new",
				"database": "_db",
				"original_hosts": ["%", "172.18.0.5", "172.18.0.9"],
			},
		}
		proof = {
			"candidate_sha": "a" * 40,
			"observed_at": guard.time.time(),
			"old_hosts": ["%", "172.18.0.5", "172.18.0.9"],
			"old_accounts_locked": True,
			"old_sessions": 0,
			"discovered_sites": list(guard.SHARED_SITES[1:]),
			"private_config": True,
			"source_idle": True,
			"old_containers_unchanged": True,
			"producer_containers_stopped": True,
			"new_user": "dlp_main_new",
			"database": "_db",
		}
		guard.validate_main_seal(state, proof, "a" * 40)
		for field, value in (
			("old_hosts", ["%"]),
			("old_accounts_locked", False),
			("old_sessions", 1),
			("discovered_sites", list(guard.SHARED_SITES)),
			("producer_containers_stopped", False),
			("private_config", False),
			("old_containers_unchanged", False),
			("observed_at", 0),
			("new_user", "_old"),
		):
			with self.subTest(field=field), self.assertRaisesRegex(AssertionError, "seal|HOLD"):
				guard.validate_main_seal(state, dict(proof, **{field: value}), "a" * 40)


class RetiredSiteReleaseTests(unittest.TestCase):
	module = JointReleaseGuardTests.module

	@contextlib.contextmanager
	def retirement(self, guard):
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			main = root / guard.SHARED_SITES[0]
			main.mkdir()
			config = {"db_name": "main", "maintenance_mode": 0}
			(main / "site_config.json").write_text(json.dumps(config))

			def digest(path):
				return hashlib.sha256(path.read_bytes()).hexdigest()

			receipt = {
				"version": 1,
				"status": "complete",
				"original_sites": list(guard.SHARED_SITES),
				"active_sites": [guard.SHARED_SITES[0]],
				"databases_retained": True,
				"main_config_sha256": digest(main / "site_config.json"),
				"main_config_without_maintenance_sha256": hashlib.sha256(
					guard.serialized({"db_name": "main"})
				).hexdigest(),
				"retired_sites": {},
				"nginx": {"container_path": "/etc/nginx/conf.d/retired-sites.conf", "sha256": "f" * 64},
			}
			for site in guard.SHARED_SITES[1:]:
				relative = ".deeplinkerp-retired-sites/2026-10-10/" + site
				retired = root / relative
				(retired / ".retirement-archive").mkdir(parents=True)
				(retired / "site_config.json").write_text(json.dumps({"db_name": site}))
				archive = retired / ".retirement-archive/database.sql.gz"
				archive.write_bytes(b"original database archive")
				receipt["retired_sites"][site] = {
					"directory": relative,
					"config_sha256": digest(retired / "site_config.json"),
					"archives": {
						".retirement-archive/database.sql.gz": {
							"sha256": digest(archive),
							"local_sha256": digest(archive),
						}
					},
				}
			path = root / ".deeplinkerp-retired-sites/2026-10-10/retirement-receipt.json"
			path.write_text(json.dumps(receipt))
			# Same native filesystem discovery algorithm, no DB or business mocks.
			native = types.SimpleNamespace(
				get_sites=lambda sites_path: sorted(
					p.name
					for p in Path(sites_path).iterdir()
					if p.is_dir() and not p.is_symlink() and (p / "site_config.json").exists()
				)
			)
			with (
				patch.dict(sys.modules, {"frappe.utils": native}),
				patch.object(guard, "BENCH_SITES", root, create=True),
			):
				yield root, path, receipt, digest

	def test_completed_pinned_retirement_derives_only_actual_main_without_changing_historical_sites(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "retirement_site_proof"), "Completed retirement proof is missing")
		with self.retirement(guard) as (_root, path, receipt, digest):
			proof = guard.retirement_site_proof(path, digest(path), original_config=True)
			self.assertEqual(proof["active_sites"], ["deeplinkerp.com"])
			self.assertEqual(guard.SHARED_SITES, tuple(receipt["original_sites"]))
			with patch.dict(
				os.environ,
				{"DEEPLINKERP_RETIREMENT_RECEIPT": str(path), "DEEPLINKERP_RETIREMENT_SHA256": digest(path)},
			):
				self.assertEqual(guard.release_sites(), ("deeplinkerp.com",))
				with self.assertRaisesRegex(AssertionError, "isolated|HOLD"):
					guard.release_sites(main_only=True)
		with patch.dict(os.environ, {}, clear=True):
			self.assertEqual(guard.release_sites(), guard.SHARED_SITES)
			self.assertEqual(guard.release_sites(main_only=True), guard.SHARED_SITES[:1])

	def test_retirement_rejects_incomplete_receipt_live_site_missing_archive_and_configuration_drift(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "retirement_site_proof"), "Completed retirement proof is missing")
		for scenario in (
			"status",
			"digest",
			"database",
			"active",
			"original",
			"local",
			"directory",
			"missing-archive",
			"archive-drift",
			"old-live",
			"unknown-live",
			"site-symlink",
			"archive-symlink",
			"main-drift",
		):
			with self.subTest(scenario=scenario), self.retirement(guard) as (root, path, receipt, digest):
				expected = digest(path)
				first = receipt["retired_sites"][guard.SHARED_SITES[1]]
				archive = root / first["directory"] / next(iter(first["archives"]))
				if scenario == "status":
					receipt["status"] = "backup_only"
				elif scenario == "database":
					receipt["databases_retained"] = False
				elif scenario == "active":
					receipt["active_sites"].append(guard.SHARED_SITES[1])
				elif scenario == "original":
					receipt["original_sites"].pop()
				elif scenario == "local":
					next(iter(first["archives"].values()))["local_sha256"] = "a" * 64
				elif scenario == "directory":
					first["directory"] = "../other"
				elif scenario == "missing-archive":
					archive.unlink()
				elif scenario == "archive-drift":
					archive.write_bytes(b"changed")
				elif scenario in {"old-live", "unknown-live"}:
					live = root / (guard.SHARED_SITES[1] if scenario == "old-live" else "unknown.site")
					live.mkdir()
					(live / "site_config.json").write_text("{}")
				elif scenario == "site-symlink":
					(root / "hidden.site").symlink_to(root / first["directory"], target_is_directory=True)
				elif scenario == "archive-symlink":
					outside = root / "shared.gz"
					outside.write_bytes(archive.read_bytes())
					archive.unlink()
					archive.symlink_to(outside)
				elif scenario == "main-drift":
					(root / "deeplinkerp.com/site_config.json").write_text('{"db_name":"other"}')
				path.write_text(json.dumps(receipt))
				if scenario != "digest":
					expected = digest(path)
				else:
					path.write_text(json.dumps(receipt) + " ")
				with self.assertRaises((AssertionError, FileNotFoundError)):
					guard.retirement_site_proof(path, expected, original_config=True)

	def test_maintenance_consumes_actual_active_sites_and_preserves_main_config_identity(self):
		guard = self.module()
		self.assertTrue(hasattr(guard, "release_sites"), "Verified release scope is missing")
		with self.retirement(guard) as (root, path, _receipt, digest):
			original_digest = digest(path)
			(root / "deeplinkerp.com/site_config.json").write_text('{"db_name":"main","maintenance_mode":1}')
			self.assertEqual(
				guard.retirement_site_proof(path, original_digest)["active_sites"], ["deeplinkerp.com"]
			)
			with self.assertRaisesRegex(AssertionError, "configuration|HOLD"):
				guard.retirement_site_proof(path, original_digest, original_config=True)
			calls = []
			tenants = root / "tenants.json"
			tenants.write_text(json.dumps({"sites": {"deeplinkerp.com": {}}}))
			with (
				patch.dict(
					os.environ,
					{
						"DEEPLINKERP_RETIREMENT_RECEIPT": str(path),
						"DEEPLINKERP_RETIREMENT_SHA256": original_digest,
					},
				),
				patch.object(
					guard,
					"restore_site_maintenance",
					side_effect=lambda base, site, original, **kw: calls.append(site),
				),
				patch.object(
					sys, "argv", ["guard", "--maintenance-restore", "--tenant-receipt", str(tenants)]
				),
				patch("builtins.print"),
			):
				guard.main()
			self.assertEqual(calls, ["deeplinkerp.com"])

	def test_persistent_retired_route_requires_exact_bind_loaded_fragment_and_real_410(self):
		guard = self.module()
		self.assertTrue(
			hasattr(guard, "verify_retirement_routing"), "Persistent retirement routing proof is missing"
		)
		for scenario in ("exact", "message", "writable", "wrong-host", "unloaded", "hash", "http"):
			with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
				path = Path(directory) / "retired-sites.conf"
				hosts = " ".join(guard.SHARED_SITES[1:] if scenario != "wrong-host" else guard.SHARED_SITES)
				content = "server { listen 8080; server_name " + hosts + "; return 410; }\n"
				if scenario == "message":
					content = content.replace(
						"return 410;", 'default_type text/plain; return 410 "Archived";'
					)
				path.write_text(content)
				proof = {
					"active_sites": ["deeplinkerp.com"],
					"receipt": {
						"nginx": {
							"container_path": "/etc/nginx/conf.d/retired-sites.conf",
							"sha256": hashlib.sha256(content.encode()).hexdigest()
							if scenario != "hash"
							else "e" * 64,
						}
					},
				}
				container = {
					"Mounts": [
						{
							"Type": "bind",
							"Source": str(path),
							"Destination": proof["receipt"]["nginx"]["container_path"],
							"RW": scenario == "writable",
						}
					],
					"State": {"Running": True},
				}
				calls = []

				def host(args):
					calls.append(args)
					if "nginx" in args:
						return (
							""
							if scenario == "unloaded"
							else "# configuration file /etc/nginx/conf.d/retired-sites.conf:\n" + content
						)
					return "200" if scenario == "http" else "410"

				with (
					patch.object(guard, "_container_inspect", return_value=container),
					patch.object(guard, "_host_call", side_effect=host),
				):
					if scenario in {"exact", "message"}:
						guard.verify_retirement_routing(proof)
						self.assertEqual(sum(call[0] == "curl" for call in calls), 3)
					else:
						with self.assertRaises(AssertionError):
							guard.verify_retirement_routing(proof)

	def test_host_drain_forwards_retirement_pin_to_runtime_but_never_narrows_raw_rq(self):
		guard = self.module()
		calls = []
		with (
			patch.dict(
				os.environ,
				{
					"DEEPLINKERP_RETIREMENT_RECEIPT": "/retirement-receipt.json",
					"DEEPLINKERP_RETIREMENT_SHA256": "a" * 64,
				},
			),
			patch.object(guard, "_host_call", side_effect=lambda args: calls.append(args) or "{}"),
		):
			guard._container_read("backend", "guard.py", "--runtime-proof")
			guard._container_read("backend", "guard.py", "--rq-snapshot")
			guard._container_read("scheduler", "guard.py", "--processes")
		self.assertIn("DEEPLINKERP_RETIREMENT_RECEIPT=/retirement-receipt.json", calls[0])
		self.assertIn("DEEPLINKERP_RETIREMENT_SHA256=" + "a" * 64, calls[0])
		self.assertFalse(any("RETIREMENT" in value for value in calls[1]))
		for command in calls:
			self.assertIn("--workdir", command)
			self.assertEqual(command[command.index("--workdir") + 1], str(guard.BENCH_SITES))

	def test_readonly_command_probes_use_native_sites_workdir_and_keep_mount_identity(self):
		guard = self.module()
		backend = {
			"Mounts": [{"Destination": str(guard.BENCH_SITES), "Type": "volume", "Name": "original-sites"}],
			"HostConfig": {"NetworkMode": "original-network"},
			"Image": "sha256:original-image",
		}
		calls = []
		with patch.object(guard, "_host_call", side_effect=lambda args: calls.append(args) or "{}"):
			guard._command_rq_snapshot(backend, __file__)
			guard._command_rq_snapshot(backend, __file__, action="--retirement-proof")
		for command in calls:
			self.assertIn("--workdir", command)
			self.assertEqual(command[command.index("--workdir") + 1], str(guard.BENCH_SITES))
			self.assertIn("original-sites:" + str(guard.BENCH_SITES) + ":ro", command)
			self.assertIn("original-network", command)
			self.assertIn("sha256:original-image", command)
			self.assertFalse(any("RETIREMENT" in value for value in command))


if __name__ == "__main__":
	unittest.main()
