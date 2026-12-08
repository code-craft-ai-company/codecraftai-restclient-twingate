"""
    .. module:: test_connector_join_ops
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Tests for the operations a Twingate connector join uses
                   (D80): remote-network lookup by name and creation, the
                   connectors inside a remote network, connector creation,
                   token generation and idempotent deletes, checked against
                   the Admin API reference (https://www.twingate.com/docs/api)
                   through a scripted fake GraphQL session.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


import logging

from typing import Any, List

import requests

from ccai import testbase

from ccai.restclient.twingate.aspectstwingate import AspectsTwingate
from ccai.restclient.twingate.exceptions import (
    TwingateAuthError, TwingateRateLimitError, VPNControlPlaneAuthKeyError,
    VPNControlPlaneMutationError, VPNControlPlaneQueryError
)
from ccai.restclient.twingate.twingateclient import (
    TwingateClient, retry_after_seconds
)

from .twingatetestsupport import (
    FakeResponse, make_client, make_credential, no_pause_aspects
)


SECRET_ACCESS = "tg-access-SECRET-0123"
SECRET_REFRESH = "tg-refresh-SECRET-4567"


def _page(nodes: List[dict], *, has_next: bool = False,
          end_cursor: Any = None) -> dict:
    rtnval = {
        "edges": [{"node": node} for node in nodes],
        "pageInfo": {"hasNextPage": has_next, "endCursor": end_cursor},
    }
    return rtnval


class _RaisingSession:
    """
        Fake session whose every send raises the given exception, counting
        the attempts.
    """

    def __init__(self, *, error: BaseException):
        self.verify = True
        self.headers = {}
        self._error = error
        self.send_count = 0
        return

    def prepare_request(self, request: Any) -> Any:
        return request

    def send(self, prepared_request: Any, **kwargs: Any) -> FakeResponse:
        self.send_count = self.send_count + 1
        raise self._error


class _StatusSession:
    """
        Fake session answering every send with one status and payload.
    """

    def __init__(self, *, status_code: int, payload: Any):
        self.verify = True
        self.headers = {}
        self._status_code = status_code
        self._payload = payload
        self.send_count = 0
        return

    def prepare_request(self, request: Any) -> Any:
        return request

    def send(self, prepared_request: Any, **kwargs: Any) -> FakeResponse:
        self.send_count = self.send_count + 1
        rtnval = FakeResponse(status_code=self._status_code,
                              payload=self._payload)
        return rtnval


def _client_with_session(session: Any) -> TwingateClient:
    client = TwingateClient(credential=make_credential())

    def fake_authenticate() -> None:
        client._session = session
        return None

    client.authenticate = fake_authenticate
    client._session = session
    return client


# ----------------------------------------------------------------------
# Remote networks
# ----------------------------------------------------------------------


def test_remote_network_create_declares_location_as_enum() -> None:
    """
        remoteNetworkCreate takes ``location: RemoteNetworkLocation``; a
        ``String`` variable in that position fails GraphQL validation.
    """
    payload = {"data": {"remoteNetworkCreate": {
        "ok": True, "error": None,
        "entity": {"id": "RN1", "name": "lab", "location": "ON_PREMISE"}}}}
    client = make_client(scripted_payloads=[payload])
    result = client.remote_networks.create(
        name="lab", location="ON_PREMISE", aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(result.remote_network_id, "RN1")
    testbase.assert_equal(body["operationName"], "RemoteNetworkCreate")
    assert "$location: RemoteNetworkLocation" in body["query"]
    assert "$name: String!" in body["query"]
    assert "$location: String" not in body["query"]
    testbase.assert_equal(body["variables"],
                          {"location": "ON_PREMISE", "name": "lab"})
    return


def test_remote_network_create_without_location_sends_no_location() -> None:
    payload = {"data": {"remoteNetworkCreate": {
        "ok": True, "error": None,
        "entity": {"id": "RN1", "name": "lab", "location": "OTHER"}}}}
    client = make_client(scripted_payloads=[payload])
    client.remote_networks.create(name="lab", aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(body["variables"], {"name": "lab"})
    return


def test_remote_network_update_declares_location_as_enum() -> None:
    payload = {"data": {"remoteNetworkUpdate": {
        "ok": True, "error": None,
        "entity": {"id": "RN1", "name": "lab", "location": "AWS"}}}}
    client = make_client(scripted_payloads=[payload])
    client.remote_networks.update(remote_network_id="RN1", location="AWS",
                                  aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    assert "$location: RemoteNetworkLocation" in body["query"]
    return


def test_remote_network_get_by_name_found() -> None:
    payload = {"data": {"remoteNetwork": {
        "id": "RN7", "name": "lab", "location": "OTHER"}}}
    client = make_client(scripted_payloads=[payload])
    result = client.remote_networks.get_by_name(
        name="lab", aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(result.remote_network_id, "RN7")
    testbase.assert_equal(body["operationName"], "GetRemoteNetworkByName")
    assert "remoteNetwork(name: $name)" in body["query"]
    testbase.assert_equal(body["variables"], {"name": "lab"})
    return


def test_remote_network_get_by_name_null_is_absent() -> None:
    client = make_client(scripted_payloads=[{"data": {"remoteNetwork": None}}])
    result = client.remote_networks.get_by_name(
        name="missing", aspects=no_pause_aspects())
    assert result is None
    return


def test_remote_network_get_by_name_not_found_error_is_absent() -> None:
    payload = {"data": {"remoteNetwork": None},
               "errors": [{"message": "RemoteNetwork matching query does not exist."}]}
    client = make_client(scripted_payloads=[payload])
    result = client.remote_networks.get_by_name(
        name="missing", aspects=no_pause_aspects())
    assert result is None
    return


def test_remote_network_iter_connectors_walks_every_page() -> None:
    first = {"data": {"remoteNetwork": {"id": "RN1", "connectors": _page(
        [{"id": "C1", "name": "a", "state": "ALIVE",
          "remoteNetwork": {"id": "RN1", "name": "lab"}}],
        has_next=True, end_cursor="CUR1")}}}
    second = {"data": {"remoteNetwork": {"id": "RN1", "connectors": _page(
        [{"id": "C2", "name": "b", "state": "DEAD_NO_HEARTBEAT",
          "remoteNetwork": {"id": "RN1", "name": "lab"}}])}}}
    client = make_client(scripted_payloads=[first, second])
    result = list(client.remote_networks.iter_connectors(
        remote_network_id="RN1", aspects=no_pause_aspects()))
    bodies = client._session.sent_bodies
    testbase.assert_equal([c.connector_id for c in result], ["C1", "C2"])
    testbase.assert_equal(result[0].remote_network_id, "RN1")
    testbase.assert_equal(bodies[0]["variables"], {"id": "RN1"})
    testbase.assert_equal(bodies[1]["variables"],
                          {"after": "CUR1", "id": "RN1"})
    assert "connectors(after: $after)" in bodies[0]["query"]
    return


def test_remote_network_iter_connectors_of_missing_network_is_empty() -> None:
    client = make_client(scripted_payloads=[{"data": {"remoteNetwork": None}}])
    result = list(client.remote_networks.iter_connectors(
        remote_network_id="GONE", aspects=no_pause_aspects()))
    testbase.assert_equal(result, [])
    return


def test_remote_network_has_resources() -> None:
    with_resource = {"data": {"remoteNetwork": {"id": "RN1", "resources":
                                                _page([{"id": "R1", "name": "db"}])}}}
    without = {"data": {"remoteNetwork": {"id": "RN1", "resources": _page([])}}}
    client = make_client(scripted_payloads=[with_resource, without])
    testbase.assert_true(client.remote_networks.has_resources(
        remote_network_id="RN1", aspects=no_pause_aspects()))
    testbase.assert_false(client.remote_networks.has_resources(
        remote_network_id="RN1", aspects=no_pause_aspects()))
    body = client._session.sent_bodies[0]
    testbase.assert_equal(body["variables"], {"first": 1, "id": "RN1"})
    return


def test_remote_network_delete_not_found_is_idempotent() -> None:
    gone_result = {"data": {"remoteNetworkDelete": {
        "ok": False, "error": "Remote network does not exist"}}}
    gone_error = {"errors": [{"message": "RemoteNetwork not found"}]}
    client = make_client(scripted_payloads=[gone_result, gone_error])
    client.remote_networks.delete(remote_network_id="GONE",
                                  aspects=no_pause_aspects())
    client.remote_networks.delete(remote_network_id="GONE",
                                  aspects=no_pause_aspects())
    return


def test_remote_network_delete_other_error_raises() -> None:
    payload = {"data": {"remoteNetworkDelete": {
        "ok": False, "error": "permission denied"}}}
    client = make_client(scripted_payloads=[payload])
    with testbase.raises(VPNControlPlaneMutationError) as caught:
        client.remote_networks.delete(remote_network_id="RN1",
                                      aspects=no_pause_aspects())
    assert "permission denied" in str(caught.exception)
    return


# ----------------------------------------------------------------------
# Connectors
# ----------------------------------------------------------------------


def test_connector_create_matches_the_documented_mutation() -> None:
    payload = {"data": {"connectorCreate": {
        "ok": True, "error": None,
        "entity": {"id": "C9", "name": "web-01-run7", "state": "DEAD_NO_HEARTBEAT",
                   "remoteNetwork": {"id": "RN1"}}}}}
    client = make_client(scripted_payloads=[payload])
    result = client.connectors.create(remote_network_id="RN1",
                                      name="web-01-run7",
                                      aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(result.connector_id, "C9")
    testbase.assert_equal(result.remote_network_id, "RN1")
    assert "$remoteNetworkId: ID!" in body["query"]
    assert "connectorCreate(" in body["query"]
    testbase.assert_equal(body["variables"],
                          {"name": "web-01-run7", "remoteNetworkId": "RN1"})
    return


def test_connector_generate_tokens_matches_the_documented_mutation() -> None:
    payload = {"data": {"connectorGenerateTokens": {
        "ok": True, "error": None,
        "connectorTokens": {"accessToken": SECRET_ACCESS,
                            "refreshToken": SECRET_REFRESH}}}}
    client = make_client(scripted_payloads=[payload])
    tokens = client.connectors.generate_tokens(connector_id="C9",
                                               aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(tokens, {"access_token": SECRET_ACCESS,
                                   "refresh_token": SECRET_REFRESH})
    assert "$connectorId: ID!" in body["query"]
    testbase.assert_equal(body["variables"], {"connectorId": "C9"})
    return


def test_connector_generate_tokens_failure_hides_the_tokens() -> None:
    payload = {"data": {"connectorGenerateTokens": {
        "ok": True, "error": None,
        "connectorTokens": {"accessToken": SECRET_ACCESS,
                            "refreshToken": None}}}}
    client = make_client(scripted_payloads=[payload])
    with testbase.raises(VPNControlPlaneAuthKeyError) as caught:
        client.connectors.generate_tokens(connector_id="C9",
                                          aspects=no_pause_aspects())
    assert SECRET_ACCESS not in str(caught.exception)
    assert SECRET_ACCESS not in str(getattr(caught.exception, "response_body", ""))
    return


def test_connector_delete_does_not_exist_is_idempotent() -> None:
    """
        The Twingate Kubernetes operator treats a connectorDelete error
        containing "does not exist" as already deleted
        (app/api/client_connectors.py, connector_delete).
    """
    payload = {"data": {"connectorDelete": {
        "ok": False, "error": "Connector with id C9 does not exist"}}}
    client = make_client(scripted_payloads=[payload])
    client.connectors.delete(connector_id="C9", aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(body["variables"], {"id": "C9"})
    return


# ----------------------------------------------------------------------
# Client-level behaviour (D31)
# ----------------------------------------------------------------------


def test_network_slug_is_the_credential_network() -> None:
    client = TwingateClient(credential=make_credential())
    testbase.assert_equal(client.network_slug, "acme")
    return


def test_401_is_not_resent_when_aspects_turn_reauthentication_off() -> None:
    session = _StatusSession(status_code=401, payload={"error": "expired"})
    client = _client_with_session(session)
    aspects = AspectsTwingate(mutation_dependency_pause_seconds=0,
                              reauthenticate=False)
    with testbase.raises(TwingateAuthError):
        client.connectors.create(remote_network_id="RN1", name="c",
                                 aspects=aspects)
    testbase.assert_equal(session.send_count, 1)
    return


def test_delivered_mutation_is_not_resent_by_default() -> None:
    """
        A read timeout means the request was delivered; the default Aspects
        never re-send it (D31).
    """
    session = _RaisingSession(error=requests.exceptions.ReadTimeout("slow"))
    client = _client_with_session(session)
    with testbase.raises(requests.exceptions.ReadTimeout):
        client.connectors.create(remote_network_id="RN1", name="c",
                                 aspects=no_pause_aspects())
    testbase.assert_equal(session.send_count, 1)
    return


def test_aspects_pass_the_d31_settings_to_the_base() -> None:
    aspects = AspectsTwingate(connection_exception_filter=None,
                              reauthenticate=False,
                              mutation_dependency_pause_seconds=0)
    assert aspects.connection_exception_filter is None
    testbase.assert_false(aspects.reauthenticate)
    testbase.assert_equal(aspects.mutation_dependency_pause_seconds, 0)
    return


def test_tokens_never_reach_the_log() -> None:
    """
        Generating tokens logs nothing that contains them.
    """
    records: List[logging.LogRecord] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)
            return

    handler = _Collect(level=logging.DEBUG)
    root = logging.getLogger()
    previous_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        payload = {"data": {"connectorGenerateTokens": {
            "ok": True, "error": None,
            "connectorTokens": {"accessToken": SECRET_ACCESS,
                                "refreshToken": SECRET_REFRESH}}}}
        client = make_client(scripted_payloads=[payload])
        client.connectors.generate_tokens(connector_id="C9",
                                          aspects=no_pause_aspects())
    finally:
        root.removeHandler(handler)
        root.setLevel(previous_level)

    for record in records:
        text = record.getMessage()
        assert SECRET_ACCESS not in text
        assert SECRET_REFRESH not in text
    return


# ----------------------------------------------------------------------
# Rate limits (D31): 429 is re-sent within the Aspects budget
# ----------------------------------------------------------------------


class _ScriptedStatusSession:
    """
        Fake session answering each send from a list of
        ``(status, payload, headers)``; the last entry repeats.
    """

    def __init__(self, *, script: List[Any]):
        self.verify = True
        self.headers = {}
        self._script = list(script)
        self.sent_bodies: List[dict] = []
        return

    def prepare_request(self, request: Any) -> Any:
        return request

    def send(self, prepared_request: Any, **kwargs: Any) -> FakeResponse:
        self.sent_bodies.append(prepared_request.json)
        entry = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        status_code, payload, headers = entry
        rtnval = FakeResponse(status_code=status_code, payload=payload)
        rtnval.headers = dict(headers)
        return rtnval


class _FakeClock:

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: List[float] = []
        return

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        return


def _rate_limited_client(script: List[Any]) -> Any:
    session = _ScriptedStatusSession(script=script)
    client = _client_with_session(session)
    clock = _FakeClock()
    client._sleep = clock.sleep
    client._monotonic = clock.monotonic
    return client, session, clock


_CREATED = {"data": {"connectorCreate": {
    "ok": True, "error": None,
    "entity": {"id": "C9", "name": "c", "state": "DEAD_NO_HEARTBEAT",
               "remoteNetwork": {"id": "RN1"}}}}}
_SLOW_DOWN = {"errors": [{"message": "rate limited"}]}


def test_429_on_a_mutation_is_resent_after_retry_after() -> None:
    """
        A 429 was refused before it ran, so even a mutation is re-sent, after
        the wait the answer names.
    """
    client, session, clock = _rate_limited_client([
        (429, _SLOW_DOWN, {"Retry-After": "7"}),
        (200, _CREATED, {}),
    ])
    aspects = AspectsTwingate(mutation_dependency_pause_seconds=0)
    result = client.connectors.create(remote_network_id="RN1", name="c",
                                      aspects=aspects)
    testbase.assert_equal(result.connector_id, "C9")
    testbase.assert_equal(len(session.sent_bodies), 2)
    testbase.assert_equal(clock.sleeps, [7.0])
    return


def test_429_without_retry_after_backs_off_exponentially() -> None:
    aspects = AspectsTwingate(mutation_dependency_pause_seconds=0,
                              rate_limit_initial_backoff_seconds=2,
                              rate_limit_max_backoff_seconds=5)
    client, session, clock = _rate_limited_client([
        (429, _SLOW_DOWN, {}), (429, _SLOW_DOWN, {}), (429, _SLOW_DOWN, {}),
        (200, _CREATED, {}),
    ])
    client.connectors.create(remote_network_id="RN1", name="c", aspects=aspects)
    testbase.assert_equal(clock.sleeps, [2.0, 4.0, 5.0])
    return


def test_429_gives_up_at_the_deadline() -> None:
    aspects = AspectsTwingate(mutation_dependency_pause_seconds=0,
                              rate_limit_deadline_seconds=20,
                              rate_limit_initial_backoff_seconds=4,
                              rate_limit_max_backoff_seconds=30)
    client, session, clock = _rate_limited_client([(429, _SLOW_DOWN, {})])
    with testbase.raises(TwingateRateLimitError) as caught:
        client.connectors.create(remote_network_id="RN1", name="c",
                                 aspects=aspects)
    # 4 + 8 = 12s waited; the next 16s wait would pass the 20s deadline.
    testbase.assert_equal(clock.sleeps, [4.0, 8.0])
    testbase.assert_equal(len(session.sent_bodies), 3)
    testbase.assert_equal(caught.exception.status_code, 429)
    assert "20 writes per minute" in str(caught.exception)
    return


def test_429_gives_up_after_the_attempts() -> None:
    aspects = AspectsTwingate(mutation_dependency_pause_seconds=0,
                              rate_limit_max_attempts=2)
    client, session, clock = _rate_limited_client([(429, _SLOW_DOWN, {"Retry-After": "1"})])
    with testbase.raises(TwingateRateLimitError):
        client.connectors.list(aspects=aspects)
    testbase.assert_equal(len(session.sent_bodies), 2)
    return


def test_default_aspects_retry_429_within_a_bounded_deadline() -> None:
    defaults = AspectsTwingate()
    assert defaults.rate_limit_max_attempts > 1
    assert 0 < defaults.rate_limit_deadline_seconds <= 120
    assert defaults.reauthenticate is False
    return


def test_other_errors_are_not_resent() -> None:
    client, session, clock = _rate_limited_client([(503, {"errors": []}, {})])
    with testbase.raises(Exception):
        client.connectors.create(remote_network_id="RN1", name="c",
                                 aspects=no_pause_aspects())
    testbase.assert_equal(len(session.sent_bodies), 1)
    testbase.assert_equal(clock.sleeps, [])
    return


def test_retry_after_accepts_seconds_and_http_dates() -> None:
    class _Resp:
        def __init__(self, headers: dict) -> None:
            self.headers = headers

    testbase.assert_equal(retry_after_seconds(resp=_Resp({"retry-after": "12"})), 12.0)
    testbase.assert_equal(retry_after_seconds(
        resp=_Resp({"Retry-After": "Wed, 21 Oct 2015 07:28:30 GMT"}),
        now=1445412500.0), 10.0)
    assert retry_after_seconds(resp=_Resp({})) is None
    assert retry_after_seconds(resp=_Resp({"Retry-After": "soon"})) is None
    return


# ----------------------------------------------------------------------
# 401 is terminal by default
# ----------------------------------------------------------------------


def test_401_is_terminal_by_default_with_a_clear_message() -> None:
    session = _StatusSession(status_code=401, payload={"error": "nope"})
    client = _client_with_session(session)
    with testbase.raises(TwingateAuthError) as caught:
        client.connectors.list(aspects=no_pause_aspects())
    testbase.assert_equal(session.send_count, 1)
    text = str(caught.exception)
    assert "HTTP 401" in text and "revoked" in text
    assert make_credential().api_token not in text
    return


def test_401_resent_once_when_aspects_opt_in() -> None:
    session = _StatusSession(status_code=401, payload={"error": "nope"})
    client = _client_with_session(session)
    with testbase.raises(TwingateAuthError):
        client.connectors.list(aspects=AspectsTwingate(
            mutation_dependency_pause_seconds=0, reauthenticate=True))
    testbase.assert_equal(session.send_count, 2)
    return


# ----------------------------------------------------------------------
# Documented shapes: resourceAccessAdd/Remove, deviceArchive
# ----------------------------------------------------------------------


def test_resource_access_add_sends_an_access_list() -> None:
    payload = {"data": {"resourceAccessAdd": {"ok": True, "error": None}}}
    client = make_client(scripted_payloads=[payload])
    client.resource_access_add(group_id="G1", resource_id="R1",
                               aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    assert "$access: [AccessInput!]!" in body["query"]
    assert "resourceAccessAdd(access: $access" in body["query"]
    assert "principalId:" not in body["query"]
    testbase.assert_equal(body["variables"],
                          {"access": [{"principalId": "G1"}], "resourceId": "R1"})
    return


def test_resource_access_remove_sends_principal_ids() -> None:
    payload = {"data": {"resourceAccessRemove": {"ok": True, "error": None}}}
    client = make_client(scripted_payloads=[payload])
    client.resource_access_remove(group_id="G1", resource_id="R1",
                                  aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    assert "$principalIds: [ID!]!" in body["query"]
    testbase.assert_equal(body["variables"],
                          {"principalIds": ["G1"], "resourceId": "R1"})
    return


def test_device_delete_archives_the_device() -> None:
    payload = {"data": {"deviceArchive": {"ok": True, "error": None}}}
    client = make_client(scripted_payloads=[payload])
    client.delete_device(device_id="D1", aspects=no_pause_aspects())
    body = client._session.sent_bodies[0]
    testbase.assert_equal(body["operationName"], "DeviceArchive")
    assert "deviceArchive(id: $id)" in body["query"]
    assert "deviceDelete" not in body["query"]
    return


# ----------------------------------------------------------------------
# Not-found must be unambiguous; permission errors are explained
# ----------------------------------------------------------------------


def test_mixed_errors_are_not_read_as_absent() -> None:
    payload = {"data": {"remoteNetwork": None}, "errors": [
        {"message": "RemoteNetwork not found"},
        {"message": "You do not have permission to read this field"}]}
    client = make_client(scripted_payloads=[payload])
    with testbase.raises(VPNControlPlaneQueryError):
        client.remote_networks.get_by_name(name="lab", aspects=no_pause_aspects())
    return


def test_generate_tokens_permission_error_names_the_key_level() -> None:
    payload = {"data": {"connectorGenerateTokens": {
        "ok": False, "error": "Permission denied", "connectorTokens": None}}}
    client = make_client(scripted_payloads=[payload])
    with testbase.raises(VPNControlPlaneAuthKeyError) as caught:
        client.connectors.generate_tokens(connector_id="C9",
                                          aspects=no_pause_aspects())
    assert "Read, Write & Provision" in str(caught.exception)
    return


def test_generate_tokens_http_403_names_the_key_level() -> None:
    session = _StatusSession(status_code=403, payload={"error": "forbidden"})
    client = _client_with_session(session)
    with testbase.raises(VPNControlPlaneAuthKeyError) as caught:
        client.connectors.generate_tokens(connector_id="C9",
                                          aspects=no_pause_aspects())
    assert "Read, Write & Provision" in str(caught.exception)
    return

