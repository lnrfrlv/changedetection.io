"""Unit coverage for routing and building alerts about failed checks."""

from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from changedetectionio.notification import default_notification_format
from changedetectionio.notification_service import NotificationService


class Watch(dict):
    open_link_override = None


@pytest.fixture
def alerts():
    watch = Watch(
        uuid='watch',
        url='https://example.com/page',
        notification_urls=['json://example.com/watch'],
        notification_format='text',
        include_filters=['.content', '//main'],
    )
    settings = {'filter_failure_notification_threshold_attempts': 4}
    datastore = Mock()
    datastore.data = {'watching': {'watch': watch}, 'settings': {'application': settings}}
    datastore.get_all_tags_for_watch.return_value = {}
    queue = Mock(spec=Queue)
    return SimpleNamespace(
        watch=watch, settings=settings, datastore=datastore, queue=queue,
        service=NotificationService(datastore, queue),
    )


def test_filter_failure_for_unknown_watch_does_not_enqueue(alerts):
    alerts.service.send_filter_failure_notification('missing')

    alerts.queue.put.assert_not_called()
    alerts.datastore.get_all_tags_for_watch.assert_not_called()


def test_muted_watch_does_not_send_to_the_system_error_destination(alerts):
    alerts.watch['notification_muted'] = True
    alerts.settings['notification_errors_urls'] = ['json://example.com/errors']

    alerts.service.send_filter_failure_notification('watch')

    alerts.queue.put.assert_not_called()


def test_filter_error_payload_contains_filters_threshold_and_custom_open_link(alerts):
    alerts.watch.open_link_override = 'https://example.com/manual-check'

    alerts.service.send_filter_failure_notification('watch')

    alerts.queue.put.assert_called_once()
    item = alerts.queue.put.call_args.args[0]
    assert '.content, //main' in item['notification_body']
    assert 'after 4 attempts' in item['notification_body']
    assert item['watch_url'] == 'https://example.com/page'
    assert item['watch_open_url'] == 'https://example.com/manual-check'
    assert item['screenshot'] is None


def test_system_error_destination_overrides_watch_destination(alerts):
    errors = ['json://example.com/errors']
    alerts.settings['notification_errors_urls'] = errors

    alerts.service.send_step_failure_notification('watch', step_n=2)

    alerts.queue.put.assert_called_once()
    item = alerts.queue.put.call_args.args[0]
    assert item['notification_urls'] == errors
    assert item['notification_format'] == default_notification_format
    alerts.datastore.get_all_tags_for_watch.assert_not_called()


def test_filter_error_uses_group_fallback_and_formats_html_links(alerts):
    alerts.watch['notification_urls'] = []
    alerts.watch['notification_format'] = ''
    alerts.settings['notification_urls'] = ['json://example.com/system']
    group_urls = ['json://example.com/group']
    alerts.datastore.get_all_tags_for_watch.return_value = {'group': {
        'notification_group_mode': 'fallback',
        'notification_urls': group_urls,
        'notification_format': 'html',
    }}

    alerts.service.send_filter_failure_notification('watch')

    alerts.queue.put.assert_called_once()
    item = alerts.queue.put.call_args.args[0]
    assert item['notification_urls'] == group_urls
    assert item['markup_text_links_to_html_links'] is True


def test_replacing_group_receives_error_instead_of_watch_and_system(alerts):
    alerts.settings['notification_urls'] = ['json://example.com/system']
    group_urls = ['json://example.com/group']
    alerts.datastore.get_all_tags_for_watch.return_value = {'group': {
        'notification_group_mode': 'replace',
        'notification_urls': group_urls,
    }}

    alerts.service.send_step_failure_notification('watch', step_n=2)

    alerts.queue.put.assert_called_once()
    item = alerts.queue.put.call_args.args[0]
    assert item['notification_urls'] == group_urls
    assert item['notification_format'] == default_notification_format
