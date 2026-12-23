"""Frozen source keys, not frozen live dashboard counts or owner choices."""
import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'data'
# SHA-256 of compact [key,status,JSON pointer] triples from the two source arrays.
LEGACY = 'd9e5b7c5657f373f866b818233d9b129952db1dbc87382d9af3718d8517afe54'


class MigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ledger = json.loads((DATA / 'migration-v2.2.json').read_text(encoding='utf-8'))
        cls.entries = cls.ledger['entries']
        data = json.loads((DATA / 'dashboard.json').read_text(encoding='utf-8'))
        cls.rows = {row['id']: row for row in data['decisions']}

    def test_source_projection(self):
        self.assertEqual(self.ledger['source']['commit'], 'efd752e3bfbfb4aa00998028ebc07147f2a45de2')
        self.assertEqual(self.ledger['source']['blob_sha'], 'd38c3187d66b235886d6cdce68a1000c60d4ad82')
        self.assertEqual(self.ledger['baseline']['blob_sha'], 'f06056458658c89e0cf9dfd71c182266bbd3d3ea')
        keys = [(e['source_key'], e['source_status'], e['source_pointer']) for e in self.entries]
        raw = json.dumps(keys, separators=(',', ':')).encode()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), LEGACY)
        self.assertEqual(len({k for k, _, _ in keys}), 19)

    def test_dispositions_are_not_authorizations(self):
        self.assertEqual(Counter(e['status'] for e in self.entries),
                         {'mapped': 4, 'superseded': 1, 'unresolved': 14})
        for e in self.entries:
            self.assertIsNone(e['approval'])
            self.assertTrue(e['reason'].strip())
            self.assertTrue(e['target_ids'] or e['status'] == 'unresolved')
            self.assertFalse(set(e['target_ids']) - self.rows.keys())

    def test_retired_cards_have_no_ruling(self):
        for key in ('msa-769-close', 'mac-batch', 'mac-v2-write',
                    'mac-p2-copy', 'mac-keychain-acceptance'):
            row = self.rows[key]
            self.assertEqual(row['status'], 'superseded')
            self.assertFalse(row['owner_action_required'])
            for field in ('result', 'approval', 'decided_by', 'decided_at', 'authorization_scope'):
                self.assertIsNone(row[field])

    def test_independent_targets(self):
        for name, repo in [('fp', 'FamilyPlatform'), ('healthy', 'Healthy')]:
            row = self.rows[f'mac-{name}-keychain']
            self.assertEqual(row['repo'], repo)
            self.assertEqual(row['target_repos'], ['kelvinhuang0327/' + repo])
        for key, parent, result, receipt in [
                ('mac-p2-execute', 'mac-p2-copy-view', 'copy_view', 'copy_verified'),
                ('mac-p2-copy-view', 'mac-p2-inventory', 'inventory', 'inventory_verified'),
                *((key, 'mac-readonly-precheck', 'precheck', 'precheck_passed')
                  for key in ('mac-chain-execute', 'mac-ranking-recalc', 'mac-lotto-v2-write'))]:
            self.assertIn({'decision_id': parent, 'result': result, 'receipt_kind': receipt},
                          self.rows[key]['requires'])

    def test_unresolved_migration_items_have_canonical_decision_rows(self):
        targets = {
            'fp-canonical-surface': ('fp-canonical-surface', 'pending', None),
            'fp-non-loopback-tls': ('fp-non-loopback-tls', 'decided', 'loopback-only'),
            'healthy-real-corpus-policy': ('healthy-real-corpus-policy', 'decided', 'synthetic-only'),
            'healthy-license': ('healthy-license', 'decided', 'rights-reserved-changelog'),
            'healthy-node-pin-relax': ('healthy-node-pin-relax', 'decided', 'lock-24.18.0'),
            'healthy-production-tls-positioning': ('healthy-production-tls-positioning', 'decided', 'local-only'),
            'in-journeys-in-ci': ('in-journeys-in-ci', 'superseded', None),
            'in-native-signing-release': ('in-native-signing-release', 'pending', None),
            'ma-void-archive-wording': ('ma-void-archive-wording', 'decided', 'adr-annotation'),
            'ma-scope-expansion-scheduler-db-kelly': ('ma-scope-expansion-scheduler-db-kelly', 'decided', 'no-expansion'),
            'sps-123-recreate-wait-or-manual-upgrade': ('sps123-next', 'decided', 'wait'),
            'msa-lotto-replay-push': ('biglotto-replay-push', 'superseded', None),
            'wordgame-description-and-license': ('wordgame-description-license', 'decided', 'A-reserve'),
            'msa-final-test-release': ('msa-final-test-run', 'decided', 'synthetic-only'),
        }
        unresolved = [entry for entry in self.entries if entry['status'] == 'unresolved']
        self.assertEqual({entry['source_key'] for entry in unresolved}, set(targets))
        for source_key, (target_id, status, result) in targets.items():
            row = self.rows[target_id]
            self.assertEqual((row['status'], row['result']), (status, result), source_key)
            self.assertIn('migration-v2.2.json:', ' '.join(row['evidence']), source_key)
            self.assertIsNone(row['approval'], source_key)
