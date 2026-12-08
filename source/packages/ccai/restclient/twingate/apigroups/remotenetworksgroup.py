"""
    .. module:: remotenetworksgroup
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the :class:`RemoteNetworksGroup` api
                   group wrapping the Twingate ``remoteNetworks`` GraphQL
                   surface.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


import os

from typing import Any, Dict, Iterator, List, Optional

from ccai.restclient.base.restapigroup import RestApiGroup

from ccai.restclient.twingate.aspectstwingate import (
    AspectsTwingate, DEFAULT_TWINGATE_ASPECTS
)
from ccai.restclient.twingate.apigroups.graphqlsupport import (
    require_query_data, require_mutation_result, errors_indicate_not_found,
    is_not_found_text
)
from ccai.restclient.twingate.exceptions import VPNControlPlaneQueryError
from ccai.restclient.twingate.model.twingateconnector import TwingateConnector
from ccai.restclient.twingate.model.twingateremotenetwork import (
    TwingateRemoteNetwork
)
from ccai.restclient.twingate.queries.build_remotenetworks import (
    build_remotenetworks
)
from ccai.restclient.twingate.queries.build_node import build_remotenetwork
from ccai.restclient.twingate.queries.build_remotenetwork_lookup import (
    build_remotenetwork_by_name, build_remotenetwork_connectors,
    build_remotenetwork_resources
)
from ccai.restclient.twingate.mutations.build_remotenetwork_mutations import (
    build_remotenetworkcreate, build_remotenetworkupdate,
    build_remotenetworkdelete
)


def _remotenetwork_from_node(*, node: Dict[str, Any]) -> TwingateRemoteNetwork:
    """
        Project a GraphQL ``RemoteNetwork`` node dictionary into a
        :class:`TwingateRemoteNetwork`.

        :param node: The GraphQL ``RemoteNetwork`` node dictionary.

        :returns: A :class:`TwingateRemoteNetwork` instance.
    """
    rtnval = TwingateRemoteNetwork(
        remote_network_id=node.get("id", ""),
        name=node.get("name", ""),
        location=node.get("location", "") or "",
    )
    return rtnval


class RemoteNetworksGroup(RestApiGroup):
    """
        Api group wrapping the Twingate ``remoteNetworks`` GraphQL surface —
        ``list``, ``iter``, ``get``, ``get_by_name``, ``iter_connectors``,
        ``has_resources``, ``create``, ``update`` and ``delete``.
    """

    def list(self, *, after: Optional[str] = None,
             aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> List[TwingateRemoteNetwork]:
        """
            List the first page of remote networks.

            :param after: Optional cursor token for the next page.
            :param aspects: Behaviour control for the call.

            :returns: A list of :class:`TwingateRemoteNetwork` records.

            :raises: :class:`VPNControlPlaneQueryError`.
        """
        request_body = build_remotenetworks(after=after)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)
        data = require_query_data(payload=payload, operation="remoteNetworks")

        results = _extract_remotenetwork_page(data=data)[0]
        rtnval = results
        return rtnval

    def iter(self, *,
             aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> Iterator[TwingateRemoteNetwork]:
        """
            Iterate every remote network across all pages using
            cursor-based paging.

            :param aspects: Behaviour control for the call.

            :returns: An iterator over :class:`TwingateRemoteNetwork`
                records.

            :raises: :class:`VPNControlPlaneQueryError`.
        """
        cursor: Optional[str] = None
        while True:
            request_body = build_remotenetworks(after=cursor)
            payload = self.client.graphql_call(
                body=request_body, aspects=aspects)
            data = require_query_data(
                payload=payload, operation="remoteNetworks")

            page_items, next_cursor = _extract_remotenetwork_page(data=data)
            for item in page_items:
                yield item

            if next_cursor is None:
                break
            cursor = next_cursor
        return

    def get(self, *, remote_network_id: str,
            aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> Optional[TwingateRemoteNetwork]:
        """
            Fetch a single remote network by identifier.

            :param remote_network_id: Provider-assigned identifier.
            :param aspects: Behaviour control for the call.

            :returns: The :class:`TwingateRemoteNetwork`, or ``None`` when
                no remote network with the supplied identifier exists.

            :raises: :class:`VPNControlPlaneQueryError`.
        """
        request_body = build_remotenetwork(remote_network_id=remote_network_id)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)
        data = require_query_data(payload=payload, operation="remoteNetwork")

        node = data.get("remoteNetwork")
        if node is None:
            rtnval: Optional[TwingateRemoteNetwork] = None
            return rtnval

        rtnval = _remotenetwork_from_node(node=node)
        return rtnval

    def get_by_name(self, *, name: str,
                    aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> Optional[TwingateRemoteNetwork]:
        """
            Fetch a single remote network by its name, using the Admin API's
            ``remoteNetwork(name: ...)`` lookup (https://www.twingate.com/docs/api,
            query ``remoteNetwork``: "Fetches a single Remote Network by ID or
            name").

            :param name: The remote network's name.
            :param aspects: Behaviour control for the call.

            :returns: The :class:`TwingateRemoteNetwork`, or ``None`` when no
                remote network has that name.

            :raises: :class:`VPNControlPlaneQueryError` on an empty name or a
                failed query.
        """
        if name is None or len(name) == 0:
            err_msg = "RemoteNetworksGroup.get_by_name requires a non-empty 'name'."
            raise VPNControlPlaneQueryError(err_msg)

        request_body = build_remotenetwork_by_name(name=name)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)
        if _payload_is_not_found(payload=payload):
            rtnval_missing: Optional[TwingateRemoteNetwork] = None
            return rtnval_missing
        data = require_query_data(payload=payload, operation="remoteNetwork")

        node = data.get("remoteNetwork")
        if node is None:
            rtnval: Optional[TwingateRemoteNetwork] = None
            return rtnval

        rtnval = _remotenetwork_from_node(node=node)
        return rtnval

    def iter_connectors(self, *, remote_network_id: str,
                        aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> Iterator[TwingateConnector]:
        """
            Iterate every connector inside one remote network across all
            pages of the ``RemoteNetwork.connectors`` connection.

            :param remote_network_id: Provider-assigned remote-network id.
            :param aspects: Behaviour control for the call.

            :returns: An iterator over :class:`TwingateConnector` records; it
                is empty when the remote network does not exist.

            :raises: :class:`VPNControlPlaneQueryError`.
        """
        cursor: Optional[str] = None
        while True:
            request_body = build_remotenetwork_connectors(
                remote_network_id=remote_network_id, after=cursor)
            payload = self.client.graphql_call(
                body=request_body, aspects=aspects)
            if _payload_is_not_found(payload=payload):
                break
            data = require_query_data(
                payload=payload, operation="remoteNetwork.connectors")

            node = data.get("remoteNetwork")
            if node is None:
                break

            page_items, next_cursor = _extract_connector_page(
                block=node.get("connectors"))
            for item in page_items:
                yield item

            if next_cursor is None:
                break
            cursor = next_cursor
        return

    def has_resources(self, *, remote_network_id: str,
                      aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> bool:
        """
            Report whether a remote network still holds any resource.

            :param remote_network_id: Provider-assigned remote-network id.
            :param aspects: Behaviour control for the call.

            :returns: ``True`` when at least one resource is assigned to the
                remote network; ``False`` when none is, or when the remote
                network does not exist.

            :raises: :class:`VPNControlPlaneQueryError`.
        """
        request_body = build_remotenetwork_resources(
            remote_network_id=remote_network_id, first=1)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)
        rtnval = False
        if _payload_is_not_found(payload=payload):
            return rtnval
        data = require_query_data(
            payload=payload, operation="remoteNetwork.resources")

        node = data.get("remoteNetwork")
        if node is not None:
            block = node.get("resources")
            if block is not None:
                edges = block.get("edges")
                if edges is not None and len(edges) > 0:
                    rtnval = True
        return rtnval

    def create(self, *, name: str, location: Optional[str] = None,
               aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> TwingateRemoteNetwork:
        """
            Create a remote network.

            :param name: Remote-network display name.
            :param location: Optional ``RemoteNetworkLocation`` enum value
                (``AWS``, ``AZURE``, ``GOOGLE_CLOUD``, ``ON_PREMISE`` or
                ``OTHER``); ``None`` lets the API apply its default
                (``OTHER``).
            :param aspects: Behaviour control for the call.

            :returns: The newly created :class:`TwingateRemoteNetwork`.

            :raises: :class:`VPNControlPlaneMutationError`.
        """
        request_body = build_remotenetworkcreate(name=name, location=location)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)
        result = require_mutation_result(
            payload=payload, mutation_name="remoteNetworkCreate")

        rtnval = _remotenetwork_from_entity(entity=result.get("entity"))
        return rtnval

    def update(self, *, remote_network_id: str, name: Optional[str] = None,
               location: Optional[str] = None,
               aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> TwingateRemoteNetwork:
        """
            Update a remote network.

            :param remote_network_id: Provider-assigned identifier.
            :param name: New display name, or ``None`` to leave unchanged.
            :param location: New location token, or ``None`` to leave
                unchanged.
            :param aspects: Behaviour control for the call.

            :returns: The updated :class:`TwingateRemoteNetwork`.

            :raises: :class:`VPNControlPlaneMutationError`.
        """
        request_body = build_remotenetworkupdate(
            remote_network_id=remote_network_id, name=name, location=location)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)
        result = require_mutation_result(
            payload=payload, mutation_name="remoteNetworkUpdate")

        rtnval = _remotenetwork_from_entity(entity=result.get("entity"))
        return rtnval

    def delete(self, *, remote_network_id: str,
               aspects: AspectsTwingate = DEFAULT_TWINGATE_ASPECTS) -> None:
        """
            Delete a remote network by identifier. A not-found answer (the
            mutation's ``error`` text, or a top-level GraphQL error, saying the
            remote network is not found / does not exist) is treated as
            success so the call is idempotent, like
            :meth:`ConnectorsGroup.delete`.

            :param remote_network_id: Provider-assigned identifier.
            :param aspects: Behaviour control for the call.

            :returns: ``None``.

            :raises: :class:`VPNControlPlaneMutationError`.
        """
        request_body = build_remotenetworkdelete(
            remote_network_id=remote_network_id)
        payload = self.client.graphql_call(body=request_body, aspects=aspects)

        errors = payload.get("errors")
        has_errors = errors is not None and len(errors) > 0
        if has_errors and errors_indicate_not_found(errors=errors):
            return None

        data = payload.get("data")
        if not has_errors and data is not None:
            result = data.get("remoteNetworkDelete")
            if result is not None and result.get("ok") is not True:
                if is_not_found_text(text=result.get("error")):
                    return None

        # Anything else that is not ok=True raises with the API's error text.
        require_mutation_result(
            payload=payload, mutation_name="remoteNetworkDelete")
        return None


def _payload_is_not_found(*, payload: Dict[str, Any]) -> bool:
    """
        Report whether a query answer is a top-level GraphQL error that says
        the looked-up node does not exist. Some clients of the Admin API see a
        missing node as ``null`` data and some as an error (the Twingate
        Kubernetes operator handles both, app/api/client_remote_networks.py),
        so both read as "absent".

        :param payload: The decoded GraphQL response.

        :returns: ``True`` when every error says "not found" (a mix with
            any other error is a failure the caller raises).
    """
    errors = payload.get("errors")
    rtnval = False
    if errors is not None and len(errors) > 0:
        rtnval = errors_indicate_not_found(errors=errors)
    return rtnval


def _remotenetwork_from_entity(*,
                               entity: Optional[Dict[str, Any]]) -> TwingateRemoteNetwork:
    """
        Project a GraphQL mutation ``entity`` block into a
        :class:`TwingateRemoteNetwork`.

        :param entity: The mutation ``entity`` block, possibly ``None``.

        :returns: A :class:`TwingateRemoteNetwork` instance.

        :raises: :class:`VPNControlPlaneQueryError` when ``entity`` is
            ``None``.
    """
    if entity is None:
        err_msg_lines = [
            "Twingate remoteNetwork mutation returned ok=True but no entity.",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise VPNControlPlaneQueryError(err_msg)

    rtnval = _remotenetwork_from_node(node=entity)
    return rtnval


def _extract_remotenetwork_page(*, data: Dict[str, Any]) -> tuple:
    """
        Extract one page of remote networks and the next cursor from a
        ``remoteNetworks`` query ``data`` block.

        :param data: The ``data`` block from a ``remoteNetworks`` query.

        :returns: A two-tuple ``(items, next_cursor)``.
    """
    block = data.get("remoteNetworks")
    if block is None:
        rtnval = ([], None)
        return rtnval

    edges = block.get("edges")
    if edges is None:
        edges = []

    results: List[TwingateRemoteNetwork] = []
    for edge in edges:
        node = edge.get("node")
        if node is None:
            continue
        results.append(_remotenetwork_from_node(node=node))

    next_cursor: Optional[str] = None
    page_info = block.get("pageInfo")
    if page_info is not None:
        has_next = page_info.get("hasNextPage", False)
        if has_next is True:
            next_cursor = page_info.get("endCursor")

    rtnval = (results, next_cursor)
    return rtnval


def _extract_connector_page(*, block: Optional[Dict[str, Any]]) -> tuple:
    """
        Extract one page of connectors and the next cursor from a
        ``RemoteNetwork.connectors`` connection block.

        :param block: The ``connectors`` connection block, possibly ``None``.

        :returns: A two-tuple ``(items, next_cursor)``.
    """
    if block is None:
        rtnval = ([], None)
        return rtnval

    edges = block.get("edges")
    if edges is None:
        edges = []

    results: List[TwingateConnector] = []
    for edge in edges:
        node = edge.get("node")
        if node is None:
            continue
        remote_network = node.get("remoteNetwork")
        remote_network_id = ""
        if remote_network is not None:
            remote_network_id = remote_network.get("id", "") or ""
        results.append(TwingateConnector(
            connector_id=node.get("id", ""),
            name=node.get("name", ""),
            remote_network_id=remote_network_id,
            state=node.get("state", "") or "",
        ))

    next_cursor: Optional[str] = None
    page_info = block.get("pageInfo")
    if page_info is not None:
        has_next = page_info.get("hasNextPage", False)
        if has_next is True:
            next_cursor = page_info.get("endCursor")

    rtnval = (results, next_cursor)
    return rtnval


__all__ = ["RemoteNetworksGroup"]
