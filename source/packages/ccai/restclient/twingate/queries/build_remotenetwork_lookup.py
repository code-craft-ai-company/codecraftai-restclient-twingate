"""
    .. module:: build_remotenetwork_lookup
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the typed GraphQL query builders that
                   look a Twingate ``RemoteNetwork`` up by name and walk the
                   connectors and resources inside one.

    HAND-AUTHORED — see the "Codegen Decision" section of ``AGENTS.md``.

    Source: the Twingate Admin API reference, https://www.twingate.com/docs/api
    (query ``remoteNetwork(id: ID, name: String)`` "Fetches a single Remote
    Network by ID or name"; type ``RemoteNetwork`` fields ``connectors`` and
    ``resources``, both Relay connections taking ``before``/``after``/
    ``first``/``last``).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


from typing import Optional

from ccai.restclient.twingate.graphqlrequestbody import GraphQLRequestBody
from ccai.restclient.twingate.queries.buildersupport import build_variables


REMOTE_NETWORK_BY_NAME_QUERY = (
    "query GetRemoteNetworkByName($name: String!) {"
    " remoteNetwork(name: $name) { id name location }"
    " }"
)

REMOTE_NETWORK_CONNECTORS_QUERY = (
    "query ListRemoteNetworkConnectors($id: ID!, $after: String) {"
    " remoteNetwork(id: $id) { id"
    " connectors(after: $after) {"
    " pageInfo { endCursor hasNextPage }"
    " edges { node { id name state remoteNetwork { id name } } }"
    " } } }"
)

REMOTE_NETWORK_RESOURCES_QUERY = (
    "query ListRemoteNetworkResources($id: ID!, $first: Int) {"
    " remoteNetwork(id: $id) { id"
    " resources(first: $first) {"
    " pageInfo { endCursor hasNextPage }"
    " edges { node { id name } }"
    " } } }"
)


def build_remotenetwork_by_name(*, name: str) -> GraphQLRequestBody:
    """
        Build the GraphQL request body that fetches one remote network by its
        name (``remoteNetwork(name: ...)``).

        :param name: The remote network's name.

        :returns: A :class:`GraphQLRequestBody`.
    """
    variables = build_variables(candidate={"name": name})
    rtnval = GraphQLRequestBody(
        query=REMOTE_NETWORK_BY_NAME_QUERY, variables=variables,
        operation_name="GetRemoteNetworkByName")
    return rtnval


def build_remotenetwork_connectors(*, remote_network_id: str,
                                   after: Optional[str] = None) -> GraphQLRequestBody:
    """
        Build the GraphQL request body that lists one page of the connectors
        inside a remote network.

        :param remote_network_id: Provider-assigned remote-network id.
        :param after: Optional cursor of the next page; ``None`` requests the
            first page.

        :returns: A :class:`GraphQLRequestBody`.
    """
    variables = build_variables(candidate={"id": remote_network_id,
                                           "after": after})
    rtnval = GraphQLRequestBody(
        query=REMOTE_NETWORK_CONNECTORS_QUERY, variables=variables,
        operation_name="ListRemoteNetworkConnectors")
    return rtnval


def build_remotenetwork_resources(*, remote_network_id: str,
                                  first: Optional[int] = None) -> GraphQLRequestBody:
    """
        Build the GraphQL request body that lists the first resources inside a
        remote network.

        :param remote_network_id: Provider-assigned remote-network id.
        :param first: Optional page size; ``None`` lets the API choose.

        :returns: A :class:`GraphQLRequestBody`.
    """
    variables = build_variables(candidate={"id": remote_network_id,
                                           "first": first})
    rtnval = GraphQLRequestBody(
        query=REMOTE_NETWORK_RESOURCES_QUERY, variables=variables,
        operation_name="ListRemoteNetworkResources")
    return rtnval


__all__ = [
    "build_remotenetwork_by_name",
    "build_remotenetwork_connectors",
    "build_remotenetwork_resources",
    "REMOTE_NETWORK_BY_NAME_QUERY",
    "REMOTE_NETWORK_CONNECTORS_QUERY",
    "REMOTE_NETWORK_RESOURCES_QUERY",
]
