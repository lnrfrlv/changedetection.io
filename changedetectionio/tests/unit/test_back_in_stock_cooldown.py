from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from changedetectionio import notification_service
from changedetectionio.store import ChangeDetectionStore


class Watch(dict):
    history = {'1700000000': 'Out of stock', '1700000060': 'In stock'}
    open_link_override = None

    def get_history_snapshot(self, timestamp):
        return self.history[timestamp]

    def extra_notification_token_values(self):
        return {}


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1700000060)
    monkeypatch.setattr(notification_service, 'time', SimpleNamespace(time=lambda: clock.now))
    return clock


@pytest.fixture
def datastore():
    watches = {
        uuid: Watch(uuid=uuid, url='https://example.com/product',
                    notification_urls=['json://example.com'], notification_format='Text')
        for uuid in ('one', 'two')
    }
    datastore = Mock()
    datastore.data = {'watching': watches, 'settings': {'application': {}}}
    datastore.get_all_tags_for_watch.return_value = {}
    datastore.update_watch.side_effect = lambda uuid, update_obj: watches[uuid].update(update_obj)
    return datastore


def test_first_repeat_and_boundary(datastore, clock):
    queue = Queue()
    service = notification_service.NotificationService(datastore, queue)

    assert service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    clock.now += 24 * 3600 - 1
    assert not service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert queue.qsize() == 1
    clock.now += 1
    assert service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert queue.qsize() == 2


def test_other_watch_and_changes_without_cooldown_are_independent(datastore, clock):
    queue = Queue()
    service = notification_service.NotificationService(datastore, queue)

    assert service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert service.send_content_changed_notification('two', back_in_stock_cooldown_hours=24)
    clock.now += 60
    assert service.send_content_changed_notification('one')
    assert service.send_content_changed_notification('one', back_in_stock_cooldown_hours=0)
    assert not service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert queue.qsize() == 4


def test_queue_rejection_does_not_start_cooldown(datastore, clock):
    queue = Mock()
    queue.put.side_effect = [False, True]
    service = notification_service.NotificationService(datastore, queue)

    assert not service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    datastore.update_watch.assert_not_called()
    assert service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert queue.put.call_count == 2


def test_one_accepted_destination_starts_cooldown(datastore, clock, monkeypatch):
    queue = Mock()
    queue.put.side_effect = [False, True]
    senders = notification_service.notification_senders(datastore, datastore.data['watching']['one'])
    senders.append({**senders[0], 'notification_urls': ['json://example.org']})
    monkeypatch.setattr(notification_service, 'notification_senders', lambda datastore, watch: senders)
    service = notification_service.NotificationService(datastore, queue)

    assert service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert not service.send_content_changed_notification('one', back_in_stock_cooldown_hours=24)
    assert queue.put.call_count == 2


def test_cooldown_survives_datastore_reload(tmp_path, clock):
    datastore = ChangeDetectionStore(datastore_path=str(tmp_path), include_default_watches=False)
    uuid = datastore.add_watch('https://example.com/product', extras={
        'processor': 'restock_diff',
        'notification_urls': ['json://example.com'],
        'notification_format': 'Text',
    })
    watch = datastore.data['watching'][uuid]
    watch.save_history_blob('Out of stock', timestamp=1700000000, snapshot_id='out-of-stock')
    watch.save_history_blob('In stock', timestamp=1700000060, snapshot_id='in-stock')
    service = notification_service.NotificationService(datastore, Queue())
    assert service.send_content_changed_notification(uuid, back_in_stock_cooldown_hours=24)

    reloaded = ChangeDetectionStore(datastore_path=str(tmp_path), include_default_watches=False)
    clock.now += 60
    queue = Queue()
    service = notification_service.NotificationService(reloaded, queue)
    assert not service.send_content_changed_notification(uuid, back_in_stock_cooldown_hours=24)
    assert queue.empty()
