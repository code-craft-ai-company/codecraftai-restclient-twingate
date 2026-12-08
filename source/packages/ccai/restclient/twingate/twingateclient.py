"""
    .. module:: twingateclient
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the :class:`TwingateClient` typed,
                   aspect-driven GraphQL client for the Twingate Admin API
                   that implements the :class:`IVPNControlPlane` protocol.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


import email.utils
import logging
import os
import time

from typing import Any, Callable, Dict, List, Optional

from requests import Response, Session

from ccai.credentials.twingateserviceaccountcredential import (
    TwingateServiceAccountCredential
)
from ccai.errors.exceptions import ConfigurationError, SemanticError
from ccai.interfaces.ivpncontrolplane import VPNDeviceRecord

from ccai.restclient.base.restclientbase import RestClientBase

from ccai.restclient.twingate.aspectstwingate import (
    AspectsTwingate, DEFAULT_TWINGATE_ASPECTS
)
from ccai.restclient.twingate.apigroups.resourcesgroup import ResourcesGroup
from ccai.restclient.twingate.apigroups.groupsgroup import GroupsGroup
from ccai.restclient.twingate.apigroups.connectorsgroup import ConnectorsGroup
from ccai.restclient.twingate.apigroups.remotenetworksgroup import (
    RemoteNetworksGroup
)
from ccai.restclient.twingate.apigroups.devicesgroup import DevicesGroup
from ccai.restclient.twingate.apigroups.graphqlsupport import (
    require_mutation_result
)
from ccai.restclient.twingate.acltranslator.parser import parse_acl_document
from ccai.restclient.twingate.acltranslator.differ import build_apply_plan
from ccai.restclient.twingate.acltranslator.executor import (
    execute_apply_plan
)
from ccai.restclient.twingate.exceptions import (
    classify_http_status,
    TwingateAuthError,
    TwingateRateLimitError,
    VPNControlPlaneAuthKeyError,
    VPNControlPlaneQueryError,
)
from ccai.restclient.twingate.graphqlrequestbody import GraphQLRequestBody
from ccai.restclient.twingate.mutations.build_resourceaccess_mutations import (
    build_resourceaccessadd, build_resourceaccessremove
)


# The Twingate Admin API publishes one un-versioned GraphQL endpoint,
# ``https://<network>.twingate.com/api/graphql/`` (trailing slash included).
GRAPHQL_LEAF = "/api/graphql/"

# The request header the Twingate Admin API reads the API token from.
API_KEY_HEADER = "X-API-KEY"

_logger = logging.getLogger(__name__)


def retry_after_seconds(*, resp: Any, now: Optional[float] = None) -> Optional[float]:
    """
        The wait a 429 answer asks for, from its ``Retry-After`` header
        (delta-seconds or an HTTP date, RFC 9110 section 10.2.3).

        :param resp: The response.
        :param now: The current epoch time (for HTTP dates); defaults to now.

        :returns: Seconds to wait (never negative), or None when the answer
                  names no wait.
    """
    headers = getattr(resp, "headers", None) or {}
    value = None
    for key, header_value in dict(headers).items():
        if str(key).lower() == "retry-after":
            value = str(header_value).strip()
            break
    if value is None or len(value) == 0:
        return None
    try:
        rtnval: Optional[float] = max(0.0, float(value))
        return rtnval
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    current = time.time() if now is None else now
    rtnval = max(0.0, when.timestamp() - current)
    return rtnval


class TwingateClient(RestClientBase):
    """
        :class:`TwingateClient` is a :class:`RestClientBase` subclass that
        POSTs typed GraphQL bodies to the Twingate Admin API and implements
        the :class:`IVPNControlPlane` protocol.

        HONESTY WARNING — Twingate diverges from the Tailscale-shaped
        intent of :class:`IVPNControlPlane` in three places:

        - ``mint_authkey`` — Twingate has no flat auth-key mint flow. The
          method treats ``tags[0]`` as a connector NAME, resolves it to a
          connector ID, then issues ``connectorGenerateTokens``. Twingate
          connector tokens are neither reusable nor ephemeral and have a
          provider-fixed lifetime, so ``reusable=True``, ``ephemeral=True``,
          or supplying more than one tag is rejected with
          :class:`SemanticError`; ``ttl_seconds`` is NOT honoured.
        - ``apply_acl`` — Twingate has NO flat-ACL primitive. The method is
          a translation, not a faithful representation: it parses a
          Tailscale-shaped flat-ACL document and converges the network to
          the equivalent Twingate resource × group × assignment state in
          three idempotent phases.
        - ``list_devices`` — Twingate ``Device`` nodes carry no overlay
          address, so every returned :class:`VPNDeviceRecord` has
          ``overlay_address=None``.

        The GraphQL endpoint URL is derived from the credential's network
        slug: ``https://<slug>.twingate.com/api/graphql/``. The API token is
        sent in the ``X-API-KEY`` header.
    """

    def __init__(self, *, credential: TwingateServiceAccountCredential,
                 host: Optional[str] = None,
                 aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS):
        """
            Initialize the Twingate GraphQL client.

            :param credential: A :class:`TwingateServiceAccountCredential`.
                The ``network_slug`` field determines the default host
                (``<slug>.twingate.com``); the ``api_token`` is sent in
                the ``X-API-KEY`` header.
            :param host: Optional explicit host override (useful for tests).
            :param aspects: Default :class:`AspectsTwingate` for calls.

            :returns: ``None``.

            :raises: :class:`ConfigurationError` when ``credential`` is
                ``None`` or is any other :class:`BaseCredential` subclass.
        """
        if credential is None:
            err_msg_lines = [
                "TwingateClient requires a TwingateServiceAccountCredential.",
                "No credential was supplied.",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(err_msg)

        if not isinstance(credential, TwingateServiceAccountCredential):
            err_msg_lines = [
                "TwingateClient requires a TwingateServiceAccountCredential.",
                f"FOUND CREDENTIAL TYPE: {type(credential).__name__}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(err_msg)

        host_value = host
        if host_value is None:
            host_value = f"{credential.network_slug}.twingate.com"

        super().__init__(
            host=host_value,
            credential=credential,
            scheme="https",
            aspects=aspects,
        )

        self._resources = ResourcesGroup(self)
        self._groups = GroupsGroup(self)
        self._connectors = ConnectorsGroup(self)
        self._remote_networks = RemoteNetworksGroup(self)
        self._devices = DevicesGroup(self)
        self._logger = logging.getLogger(__name__)
        # Clock and sleep used by the 429 retry; tests replace them.
        self._sleep: Callable[[float], None] = time.sleep
        self._monotonic: Callable[[], float] = time.monotonic
        return

    @property
    def network_slug(self) -> str:
        """
            Return the Twingate network (tenant) name this client talks to:
            the ``<network>`` of ``https://<network>.twingate.com``. A
            Twingate connector is configured with the same name in its
            ``TWINGATE_NETWORK`` setting
            (https://www.twingate.com/docs/deploy-connector-with-docker-compose).

            :returns: The credential's network slug.
        """
        credential: TwingateServiceAccountCredential = self._credential
        rtnval = credential.network_slug
        return rtnval

    @property
    def resources(self) -> ResourcesGroup:
        """
            Return the resources api group.

            :returns: A :class:`ResourcesGroup`.
        """
        rtnval = self._resources
        return rtnval

    @property
    def groups(self) -> GroupsGroup:
        """
            Return the groups api group.

            :returns: A :class:`GroupsGroup`.
        """
        rtnval = self._groups
        return rtnval

    @property
    def connectors(self) -> ConnectorsGroup:
        """
            Return the connectors api group.

            :returns: A :class:`ConnectorsGroup`.
        """
        rtnval = self._connectors
        return rtnval

    @property
    def remote_networks(self) -> RemoteNetworksGroup:
        """
            Return the remote-networks api group.

            :returns: A :class:`RemoteNetworksGroup`.
        """
        rtnval = self._remote_networks
        return rtnval

    @property
    def devices(self) -> DevicesGroup:
        """
            Return the devices api group.

            :returns: A :class:`DevicesGroup`.
        """
        rtnval = self._devices
        return rtnval

    def authenticate(self) -> None:
        """
            Establish the :class:`Session` used for GraphQL calls. Sets the
            ``X-API-KEY: <token>`` header from the
            :class:`TwingateServiceAccountCredential`, which is how the
            Twingate Admin API authenticates a request. No ``Authorization``
            header is sent; the network is selected by the host name
            (``<slug>.twingate.com``), not by a header.

            :returns: ``None``.
        """
        credential: TwingateServiceAccountCredential = self._credential

        session = Session()
        session.verify = self._verify_certificate
        session.headers.update({
            API_KEY_HEADER: credential.api_token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        })

        self._session = session
        return None

    def graphql_call(self, *, body: GraphQLRequestBody,
                     aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> Dict[str, Any]:
        """
            POST a typed GraphQL request body to the Twingate endpoint and
            return the decoded JSON payload.

            :param body: A :class:`GraphQLRequestBody` produced by a typed
                builder.
            :param aspects: Behaviour control for the call.

            :returns: The decoded GraphQL response payload as a dictionary.

            :raises: :class:`TwingateApiError` (or one of its subclasses
                :class:`TwingateAuthError`, :class:`TwingateNotFoundError`,
                :class:`TwingateRateLimitError`,
                :class:`TwingateServerError`) when the API returns a non-2xx
                HTTP response.
            :raises: :class:`VPNControlPlaneQueryError` when the response
                body is not valid JSON.

            Retries (D31): an HTTP 429 (rate limit; refused before the
            request ran, so safe to re-send even for a mutation) is re-sent
            after the ``Retry-After`` wait, or an exponential backoff, within
            ``aspects.rate_limit_max_attempts`` and
            ``aspects.rate_limit_deadline_seconds``; then it surfaces as
            :class:`TwingateRateLimitError`.  A 401 is terminal by default and
            raises :class:`TwingateAuthError` naming what to check; with
            ``aspects.reauthenticate=True`` the session is re-established and
            the call re-sent once.  No other failure re-sends the request
            here: transport retries follow the caller's Aspects in
            ``RestClientBase`` (connect-phase failures only by default), so a
            delivered mutation is never sent twice.
        """
        payload_dict = body.as_payload()

        # NOT serialised here.  RestClientBase hands the body to requests as
        # `json=body`, which encodes it; pre-encoding to bytes made every
        # GraphQL call double-encode, and requests cannot JSON-encode bytes.
        encoded_body = payload_dict

        operation_name = body.operation_name
        if operation_name is None:
            operation_name = "<unspecified>"
        context_msg = f"twingate-graphql:{operation_name}"

        # Every status is accepted by the transport (see
        # _send_with_rate_limit_retry) so it does not raise an untyped HTTP
        # error; non-2xx answers become typed TwingateApiErrors below.

        resp = self._send_with_rate_limit_retry(
            body=encoded_body, context_msg=context_msg,
            operation_name=operation_name, aspects=aspects)

        # A 401 is terminal by default: Twingate API keys are static, so
        # re-establishing the session sends the same key again.  A caller may
        # still opt in to one re-send (``AspectsTwingate(reauthenticate=True)``);
        # a 401 is refused before the request runs, so that cannot apply a
        # mutation twice.
        may_reauthenticate = bool(getattr(aspects, "reauthenticate", False))
        if resp.status_code == 401 and may_reauthenticate:
            self.authenticate()
            resp = self._send_with_rate_limit_retry(
                body=encoded_body, context_msg=context_msg,
                operation_name=operation_name, aspects=aspects)

        if resp.status_code == 401:
            err_msg_lines = [
                "Twingate rejected the API key (HTTP 401).",
                f"OPERATION: {operation_name}",
                f"NETWORK: {self.network_slug}",
                "Check that the credential holds an API key generated in "
                "this network's Admin console and that the key has not been "
                "revoked or expired; re-sending the same key does not help.",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise TwingateAuthError(err_msg, status_code=401,
                                    response_body=resp.text)

        status_code = resp.status_code
        if not (200 <= status_code < 300):
            response_text = ""
            if resp.text is not None:
                response_text = resp.text
            api_error = classify_http_status(
                status_code=status_code,
                operation=operation_name,
                response_body=response_text,
            )
            raise api_error

        try:
            decoded = resp.json()
        except ValueError as decode_err:
            resp_text = ""
            if resp.text is not None:
                resp_text = resp.text[:512]
            err_msg_lines = [
                "Twingate GraphQL response was not valid JSON.",
                f"OPERATION: {operation_name}",
                f"STATUS: {resp.status_code}",
                f"BODY: {resp_text}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise VPNControlPlaneQueryError(
                err_msg,
                response_body=resp.text,
                status_code=resp.status_code,
            ) from decode_err

        rtnval = decoded
        return rtnval

    def _send_with_rate_limit_retry(self, *, body: Any, context_msg: str,
                                    operation_name: str,
                                    aspects: AspectsTwingate) -> Response:
        """
            Send one GraphQL POST, re-sending only while the API answers 429
            (D31; see :meth:`graphql_call`).

            :returns: The first non-429 response, or the last 429 when the
                      attempts or the deadline run out (it then raises).

            :raises: :class:`TwingateRateLimitError` when the 429s outlast
                     the attempts or the deadline.
        """
        all_statuses = list(range(200, 600))
        max_attempts = int(getattr(aspects, "rate_limit_max_attempts", 1))
        deadline_seconds = float(getattr(aspects, "rate_limit_deadline_seconds", 0.0))
        backoff = float(getattr(aspects, "rate_limit_initial_backoff_seconds", 0.0))
        max_backoff = float(getattr(aspects, "rate_limit_max_backoff_seconds", 0.0))
        started = self._monotonic()

        attempt = 0
        waited = 0.0
        while True:
            attempt += 1
            resp: Response = self.perform_call(
                leaf=GRAPHQL_LEAF,
                method="POST",
                params=None,
                body=body,
                exp_status=all_statuses,
                headers=None,
                context_msg=context_msg,
                aspects=aspects,
            )
            if resp.status_code != 429:
                return resp

            asked = retry_after_seconds(resp=resp)
            delay = asked if asked is not None else min(backoff, max_backoff)
            remaining = deadline_seconds - (self._monotonic() - started)
            if attempt >= max_attempts or delay > remaining:
                break
            _logger.warning("Twingate rate limit (HTTP 429) on %s; re-sending "
                            "in %.1fs (attempt %d of %d).", operation_name,
                            delay, attempt + 1, max_attempts)
            self._sleep(delay)
            waited += delay
            backoff = backoff * 2 if backoff > 0 else max_backoff

        err_msg_lines = [
            "Twingate kept answering HTTP 429 (rate limit); giving up.",
            f"OPERATION: {operation_name}",
            f"ATTEMPTS: {attempt}",
            f"WAITED: {waited:.1f}s",
            "The Admin API allows 60 reads and 20 writes per minute per "
            "account; raise AspectsTwingate.rate_limit_deadline_seconds / "
            "rate_limit_max_attempts or spread the work out.",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise TwingateRateLimitError(err_msg, status_code=429,
                                     response_body=resp.text)

    def resource_access_add(self, *, group_id: str, resource_id: str,
                            aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> None:
        """
            Issue a ``resourceAccessAdd`` mutation binding a group to a
            resource.

            :param group_id: Provider-assigned group identifier.
            :param resource_id: Provider-assigned resource identifier.
            :param aspects: Behaviour control for the call.

            :returns: ``None``.

            :raises: :class:`VPNControlPlaneACLError`.
        """
        request_body = build_resourceaccessadd(
            group_id=group_id, resource_id=resource_id)
        payload = self.graphql_call(body=request_body, aspects=aspects)
        require_mutation_result(
            payload=payload, mutation_name="resourceAccessAdd",
            acl_phase=True)
        return None

    def resource_access_remove(self, *, group_id: str, resource_id: str,
                               aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> None:
        """
            Issue a ``resourceAccessRemove`` mutation removing a group from
            a resource.

            :param group_id: Provider-assigned group identifier.
            :param resource_id: Provider-assigned resource identifier.
            :param aspects: Behaviour control for the call.

            :returns: ``None``.

            :raises: :class:`VPNControlPlaneACLError`.
        """
        request_body = build_resourceaccessremove(
            group_id=group_id, resource_id=resource_id)
        payload = self.graphql_call(body=request_body, aspects=aspects)
        require_mutation_result(
            payload=payload, mutation_name="resourceAccessRemove",
            acl_phase=True)
        return None

    # ------------------------------------------------------------------
    # IVPNControlPlane methods
    # ------------------------------------------------------------------

    def mint_authkey(self, *, reusable: bool, ephemeral: bool,
                     tags: List[str], ttl_seconds: int,
                     aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> str:
        """
            Mint a Twingate connector token bundle.

            HONESTY WARNING — Twingate has no flat auth-key mint flow.
            ``tags[0]`` is interpreted as a connector NAME; it is resolved
            against ``connectors.list()`` and the resolved id is passed to
            ``connectorGenerateTokens``. Twingate connector tokens carry no
            per-token reusable/ephemeral semantics, so ``reusable=True`` or
            ``ephemeral=True`` is rejected with :class:`SemanticError`
            BEFORE any network call. ``ttl_seconds`` is accepted for
            protocol conformance but NOT honoured — Twingate connector
            tokens have a provider-fixed lifetime. Supplying more than one
            tag is rejected because a connector token is scoped to exactly
            one connector.

            :param reusable: Must be ``False``; Twingate has no per-token
                reusable semantics.
            :param ephemeral: Must be ``False``; Twingate has no per-token
                ephemeral semantics.
            :param tags: Connector identity. ``tags[0]`` is the connector
                name; exactly one tag is required.
            :param ttl_seconds: Accepted for protocol conformance; unused.
            :param aspects: Behaviour control for the call.

            :returns: The combined ``"<accessToken>:<refreshToken>"``
                string.

            :raises: :class:`SemanticError` when ``tags`` is empty, holds
                more than one entry, or when ``reusable`` or ``ephemeral``
                is truthy — Twingate connector tokens carry no per-token
                reusable/ephemeral semantics.
            :raises: :class:`VPNControlPlaneAuthKeyError` when the connector
                name does not resolve.
        """
        if reusable:
            err_msg_lines = [
                "Twingate mint_authkey does not support reusable tokens.",
                ("Twingate connector tokens have no per-token reusable "
                 "semantics — pass reusable=False."),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        if ephemeral:
            err_msg_lines = [
                "Twingate mint_authkey does not support ephemeral tokens.",
                ("Twingate connector tokens have no per-token ephemeral "
                 "semantics — pass ephemeral=False."),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        if tags is None or len(tags) == 0:
            err_msg_lines = [
                "Twingate mint_authkey requires a connector identity.",
                ("The 'tags' parameter must contain exactly one entry (the "
                 "connector name)."),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        if len(tags) > 1:
            err_msg_lines = [
                ("Twingate connector tokens are scoped to a single "
                 "connector."),
                "The 'tags' parameter must contain exactly one entry.",
                f"FOUND TAGS: {tags}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        connector_name = tags[0]
        connector_id = self._resolve_connector_id_by_name(
            name=connector_name, aspects=aspects)

        tokens = self._connectors.generate_tokens(
            connector_id=connector_id, aspects=aspects)

        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]

        rtnval = f"{access_token}:{refresh_token}"
        return rtnval

    def list_devices(self, *,
                     aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> List[VPNDeviceRecord]:
        """
            Enumerate Twingate ``Device`` nodes as :class:`VPNDeviceRecord`
            entries.

            HONESTY WARNING — Twingate devices carry no overlay address, so
            every record has ``overlay_address=None``. Twingate does not
            attach free-form tags to devices, so ``tags`` is always empty.

            :param aspects: Behaviour control for the call.

            :returns: A list of :class:`VPNDeviceRecord` entries.

            :raises: :class:`VPNControlPlaneQueryError`.
        """
        # Every page, not just the first (MYT-101).
        devices = list(self._devices.iter(aspects=aspects))

        results: List[VPNDeviceRecord] = []
        for device in devices:
            last_seen: Optional[str] = None
            if device.last_connected_at is not None and len(device.last_connected_at) > 0:
                last_seen = device.last_connected_at

            os_value: Optional[str] = None
            if device.os_name is not None and len(device.os_name) > 0:
                os_value = device.os_name

            record = VPNDeviceRecord(
                device_id=device.device_id,
                hostname=device.name,
                overlay_address=None,
                tags=[],
                os=os_value,
                last_seen=last_seen,
            )
            results.append(record)

        rtnval = results
        return rtnval

    def delete_device(self, *, device_id: str,
                      aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> None:
        """
            De-register a Twingate device by identifier: the Admin API
            removes a device with ``deviceArchive`` (it has no
            ``deviceDelete``). The call is a no-op when the device is already
            absent (idempotent contract).

            :param device_id: Provider-assigned device identifier.
            :param aspects: Behaviour control for the call.

            :returns: ``None``.

            :raises: :class:`VPNControlPlaneMutationError` for any error
                other than not-found.
        """
        self._devices.delete(device_id=device_id, aspects=aspects)
        return None

    def apply_acl(self, *, acl_doc: dict, prune: bool = False,
                  aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> None:
        """
            Apply a Tailscale-shaped flat-ACL document to the Twingate
            network through an idempotent three-phase RBAC translation.

            HONESTY WARNING — Twingate has NO flat-ACL primitive. This
            method is a translation, not a faithful representation. The
            Tailscale-shaped document is parsed into a provider-neutral
            intermediate model; the model is set-diffed against the current
            Twingate state; and the resulting plan is executed in three
            phases — (1) resources, (2) groups, (3) resource-group
            assignments — pausing ``mutation_dependency_pause_seconds``
            between dependent phases.

            Idempotence — applying the same document twice issues zero
            mutations on the second call because the set-diff produces
            empty phases when the network already matches.

            Pruning — by default nothing the document does not mention is
            deleted: resources and groups absent from the document are left
            alone, and only assignments between a resource and a group that
            the document both declares are removed when no rule grants
            them. With ``prune=True`` the document is authoritative for the
            whole network: absent resources and groups are deleted and every
            assignment no rule grants is removed. Groups Twingate manages
            itself (``SYSTEM`` and ``SYNCED`` types, e.g. ``Everyone``) are
            never deleted.

            :param acl_doc: A Tailscale-shaped flat-ACL JSON document
                exposing ``hosts``, ``groups`` and ``acls``. An optional
                top-level ``twingate`` block may carry
                ``remote_network_id`` used as the parent network for every
                derived resource.
            :param prune: When ``True``, delete resources and groups the
                document does not mention and remove every assignment no
                rule grants. Defaults to ``False``.
            :param aspects: Behaviour control for the call.

            :returns: ``None``.

            :raises: :class:`SemanticError` when ``acl_doc`` is malformed;
                no mutation runs in that case.
            :raises: :class:`VPNControlPlaneACLError` when a phase fails.
        """
        default_remote_network_id = ""
        if isinstance(acl_doc, dict):
            twingate_block = acl_doc.get("twingate")
            if isinstance(twingate_block, dict):
                candidate = twingate_block.get("remote_network_id", "")
                if isinstance(candidate, str):
                    default_remote_network_id = candidate

        # Parse first — malformed input raises SemanticError before any
        # network read or mutation runs.
        desired = parse_acl_document(
            acl_doc=acl_doc,
            default_remote_network_id=default_remote_network_id)

        # The diff needs the whole network, not the first page: a missed
        # page would plan duplicate creates for its objects (MYT-101).
        current_resources = list(self._resources.iter(aspects=aspects))
        current_groups = list(self._groups.iter(aspects=aspects))
        current_edges = self._resources.iter_assignments(aspects=aspects)

        plan = build_apply_plan(
            desired=desired,
            current_resources=current_resources,
            current_groups=current_groups,
            current_edges=current_edges,
            prune=prune)

        resources_by_name = {}
        for resource in current_resources:
            resources_by_name[resource.name] = resource

        groups_by_name = {}
        for group in current_groups:
            groups_by_name[group.name] = group

        execute_apply_plan(
            plan=plan,
            resources=self._resources,
            groups=self._groups,
            access=self,
            resources_by_name=resources_by_name,
            groups_by_name=groups_by_name,
            aspects=aspects)

        return None

    def _resolve_connector_id_by_name(self, *, name: str,
                                      aspects: AspectsTwingate) -> str:
        """
            Resolve a connector identifier from its display name by listing
            existing connectors.

            :param name: Display name of the connector.
            :param aspects: Behaviour control for the call.

            :returns: The provider-assigned connector identifier.

            :raises: :class:`VPNControlPlaneAuthKeyError` when no connector
                or more than one connector with the supplied name exists.
        """
        connectors = list(self._connectors.iter(aspects=aspects))

        matched_ids: List[str] = []
        for connector in connectors:
            if connector.name == name:
                matched_ids.append(connector.connector_id)

        if len(matched_ids) == 0:
            err_msg_lines = [
                "Twingate connector lookup by name returned no match.",
                f"NAME: {name}",
                f"AVAILABLE: {[c.name for c in connectors]}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise VPNControlPlaneAuthKeyError(err_msg)

        if len(matched_ids) > 1:
            err_msg_lines = [
                "Twingate connector lookup by name was ambiguous.",
                f"NAME: {name}",
                f"MATCHED IDS: {matched_ids}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise VPNControlPlaneAuthKeyError(err_msg)

        rtnval = matched_ids[0]
        return rtnval


__all__ = ["TwingateClient", "GRAPHQL_LEAF", "API_KEY_HEADER"]
