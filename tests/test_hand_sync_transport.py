"""Regression für serverseitigen JSON-String und echten Lua-Handler.
Lua-Untertests brauchen optional Lupa (privat vorhanden); Scheduler/JSON sind Modelle,
kein MoonSharp-/Native-/HTTP-Integrationstest. Keine Netzwerklistener.
"""
import importlib
import json
from pathlib import Path
import unittest
from types import SimpleNamespace

import server_mobile_actions

try:
    from lupa.lua52 import LuaRuntime
except ImportError:
    LuaRuntime = None


class HandSyncServerTest(unittest.TestCase):
    def setUp(self):
        self.server = importlib.reload(server_mobile_actions)
        self.sent = []
        self.server.table_ready = True
        self.server.helper_instance = "helper:actual"
        self.server.sync_run = "run:actual"
        self.server.get_tts_api_chatgpt = lambda: SimpleNamespace(custom_message=self.sent.append)

    def test_colors_are_json_string_with_unchanged_envelope(self):
        self.server.request_tts_hand_sync_for_colors(["Red", "Blue", "Red", "invalid"])
        self.assertEqual(len(self.sent), 1)
        message = self.sent[0]
        self.assertEqual(set(message), {"action", "helper", "run", "colors_json", "force"})
        self.assertIsInstance(message["colors_json"], str)
        self.assertEqual(json.loads(message["colors_json"]), ["Red", "Blue"])
        self.assertEqual(message["action"], "request_hand_sync")
        self.assertEqual(message["helper"], "helper:actual")
        self.assertEqual(message["run"], "run:actual")
        self.assertIs(message["force"], True)

    def test_unready_or_empty_has_no_transport(self):
        self.server.table_ready = False
        self.server.request_tts_hand_sync_for_colors(["Red"])
        self.server.table_ready = True
        self.server.request_tts_hand_sync_for_colors(["invalid"])
        self.assertEqual(self.sent, [])


@unittest.skipIf(LuaRuntime is None, "Lua-Untertests benötigen Lupa; native Abnahme weiterhin separat")
class HandSyncLuaTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.calls = []
        self.lua.globals().record_hand = lambda color, reason, delay, force: self.calls.append(("hand", color, reason, delay, force))
        self.lua.globals().record_table = lambda reason, delay, force: self.calls.append(("table", reason, delay, force))

        def decode(value):
            def convert(x):
                if isinstance(x, list):
                    return self.lua.table_from({i+1:convert(v) for i,v in enumerate(x) if v is not None})
                if isinstance(x, dict):
                    return self.lua.table_from({k:convert(v) for k,v in x.items()})
                return x
            return convert(json.loads(value))
        self.lua.globals().decode_json = decode
        self.lua.execute("JSON={decode=decode_json}")
        source = Path(server_mobile_actions.__file__).with_name("helper_object_mobile_actions.lua").read_text(encoding="utf-8")
        # Unveränderter ganzer Helper; nur VM-lokale Ausgangsbindung und Scheduler-Modell.
        self.lua.execute(source + '''
snapshot_ready=true;helper_instance='helper:actual';sync_run='run:actual'
TRACKED_COLORS={'White','Brown','Red','Orange','Green','Blue','Purple'}
scheduleHandScan_TTSmobile=record_hand
scheduleTableScan_TTSmobile=record_table
''')

    def send(self, value='["Red","Blue"]', **extra):
        message = dict(action="request_hand_sync", helper="helper:actual", run="run:actual", colors_json=value, force=True)
        message.update(extra)
        self.lua.globals().handleExternalMessage_TTSmobile(self.lua.table_from(message))

    def test_valid_colors_schedule_every_hand_and_table_with_force(self):
        self.send()
        self.assertEqual(self.calls, [("hand", "Red", "request_hand_sync", .1, True),
                                    ("hand", "Blue", "request_hand_sync", .1, True),
                                    ("table", "request_hand_sync", .1, True)])

    def test_bad_array_rejected_atomically(self):
        for value in ('broken', '{}', '{"1":"Red"}', '"Red"', 'null',
                      '["Red",42]', '["Red",null,"Blue"]', '["Red",null]', '[null]',
                      '["Red",{}]', '["Red",true]'):
            with self.subTest(value=value):
                self.calls.clear()
                self.send(value)
                self.assertEqual(self.calls, [])

    def test_unavailable_colors_skipped_without_rejecting_valid_colors(self):
        for color in ("Yellow", "Teal", "Pink", "Grey"):
            with self.subTest(color=color):
                self.calls.clear()
                self.send(json.dumps(["Red", color, "Blue"]))
                self.assertEqual(self.calls, [("hand", "Red", "request_hand_sync", .1, True),
                                            ("hand", "Blue", "request_hand_sync", .1, True),
                                            ("table", "request_hand_sync", .1, True)])

    def test_userdata_field_not_coerced(self):
        self.send(object())
        self.assertEqual(self.calls, [])

    def test_stale_helper_and_run_have_no_effect(self):
        self.send(helper="old")
        self.send(run="old")
        self.assertEqual(self.calls, [])

    def test_force_is_still_strict_boolean(self):
        self.send('["Red"]', force="true")
        self.assertEqual(self.calls, [("hand", "Red", "request_hand_sync", .1, False),
                                    ("table", "request_hand_sync", .1, False)])

    def test_card_action_guids_json_path_unchanged(self):
        self.lua.execute("handleCardAction_TTSmobile=function(data,guids) record_hand(guids[1], data.action, 0, false) end")
        self.send(action="card_action", guids_json='["abcdef"]')
        self.assertEqual(self.calls, [("hand", "abcdef", "card_action", 0, False)])


if __name__ == "__main__":
    unittest.main()
