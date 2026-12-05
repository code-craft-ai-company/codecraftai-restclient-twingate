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


import logging
import os

from typing import Any, Dict, List, Optional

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
        return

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

            A single transparent re-authentication is attempted when the
            API rejects the call with HTTP 401 (an expired token). The
            session is re-established and the call retried exactly once; a
            second 401 surfaces as a :class:`TwingateAuthError`.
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

        # Accept every status so transport does not raise an untyped HTTP
        # error. The non-2xx reclassification into a typed TwingateApiError
        # happens explicitly below, preserving the status code and body.
        all_statuses = list(range(200, 600))

        resp: Response = self.perform_call(
            leaf=GRAPHQL_LEAF,
            method="POST",
            params=None,
            body=encoded_body,
            exp_status=all_statuses,
            headers=None,
            context_msg=context_msg,
            aspects=aspects,
        )

        # Mint-once-retry: an expired token yields a 401. Re-establish the
        # session and retry exactly once before surfacing the auth error.
        if resp.status_code == 401:
            self.authenticate()
            resp = self.perform_call(
                leaf=GRAPHQL_LEAF,
                method="POST",
                params=None,
                body=encoded_body,
                exp_status=all_statuses,
                headers=None,
                context_msg=context_msg,
                aspects=aspects,
            )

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
            De-register a Twingate device by identifier. The call is a
            no-op when the device is already absent (idempotent contract).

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
