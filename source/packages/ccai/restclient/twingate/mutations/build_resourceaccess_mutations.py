"""
    .. module:: build_resourceaccess_mutations
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the typed GraphQL mutation builders
                   for the Twingate resource-access assignment mutations
                   (``resourceAccessAdd``, ``resourceAccessRemove``).

    HAND-AUTHORED — see the "Codegen Decision" section of ``AGENTS.md``.
    DO NOT EDIT BY HAND once GraphQL introspection codegen is live; regenerate
    via ``python -m ccai.restclient.twingate._codegen.import_schema``.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from ccai.restclient.twingate.graphqlrequestbody import GraphQLRequestBody
from ccai.restclient.twingate.queries.buildersupport import build_variables


# https://www.twingate.com/docs/api (Mutations): resourceAccessAdd(access:
# [AccessInput!]!, resourceId: ID!) and resourceAccessRemove(principalIds:
# [ID!]!, resourceId: ID!); AccessInput carries principalId: ID! (a Group or
# Service Account) plus optional policy fields this client leaves unset.
# There is no principalId argument on either mutation.
RESOURCE_ACCESS_ADD_MUTATION = (
    "mutation ResourceAccessAdd($access: [AccessInput!]!, $resourceId: ID!) {"
    " resourceAccessAdd(access: $access,"
    " resourceId: $resourceId) { ok error }"
    " }"
)

RESOURCE_ACCESS_REMOVE_MUTATION = (
    "mutation ResourceAccessRemove($principalIds: [ID!]!, $resourceId: ID!) {"
    " resourceAccessRemove(principalIds: $principalIds,"
    " resourceId: $resourceId) { ok error }"
    " }"
)


def build_resourceaccessadd(*, group_id: str,
                            resource_id: str) -> GraphQLRequestBody:
    """
        Build the GraphQL request body for the Twingate
        ``resourceAccessAdd`` mutation binding a group to a resource.

        :param group_id: Provider-assigned group identifier (the
            ``principalId`` of the single ``AccessInput``).
        :param resource_id: Provider-assigned resource identifier.

        :returns: A :class:`GraphQLRequestBody`.
    """
    variables = build_variables(candidate={
        "access": [{"principalId": group_id}],
        "resourceId": resource_id,
    })
    rtnval = GraphQLRequestBody(
        query=RESOURCE_ACCESS_ADD_MUTATION, variables=variables,
        operation_name="ResourceAccessAdd")
    return rtnval


def build_resourceaccessremove(*, group_id: str,
                               resource_id: str) -> GraphQLRequestBody:
    """
        Build the GraphQL request body for the Twingate
        ``resourceAccessRemove`` mutation removing a group from a resource.

        :param group_id: Provider-assigned group identifier (the one
            entry of ``principalIds``).
        :param resource_id: Provider-assigned resource identifier.

        :returns: A :class:`GraphQLRequestBody`.
    """
    variables = build_variables(candidate={
        "principalIds": [group_id],
        "resourceId": resource_id,
    })
    rtnval = GraphQLRequestBody(
        query=RESOURCE_ACCESS_REMOVE_MUTATION, variables=variables,
        operation_name="ResourceAccessRemove")
    return rtnval


__all__ = [
    "build_resourceaccessadd",
    "build_resourceaccessremove",
    "RESOURCE_ACCESS_ADD_MUTATION",
    "RESOURCE_ACCESS_REMOVE_MUTATION",
]
