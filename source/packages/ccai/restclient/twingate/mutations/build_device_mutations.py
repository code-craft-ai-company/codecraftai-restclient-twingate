"""
    .. module:: build_device_mutations
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the typed GraphQL mutation builder
                   that removes a Twingate device (``deviceArchive``).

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


# The Admin API has no deviceDelete mutation; devices are archived
# (https://www.twingate.com/docs/api, Mutations: deviceArchive(id: ID!),
# deviceBlock, deviceUnarchive, deviceUnblock, deviceUpdate).
DEVICE_ARCHIVE_MUTATION = (
    "mutation DeviceArchive($id: ID!) {"
    " deviceArchive(id: $id) { ok error }"
    " }"
)

#: Kept for callers of the 1.x name; the mutation sent is deviceArchive.
DEVICE_DELETE_MUTATION = DEVICE_ARCHIVE_MUTATION


def build_devicearchive(*, device_id: str) -> GraphQLRequestBody:
    """
        Build the GraphQL request body for the Twingate ``deviceArchive``
        mutation (how a device is removed through the Admin API).

        :param device_id: Provider-assigned device identifier.

        :returns: A :class:`GraphQLRequestBody`.
    """
    variables = build_variables(candidate={"id": device_id})
    rtnval = GraphQLRequestBody(
        query=DEVICE_ARCHIVE_MUTATION, variables=variables,
        operation_name="DeviceArchive")
    return rtnval


def build_devicedelete(*, device_id: str) -> GraphQLRequestBody:
    """
        The 1.x name of :func:`build_devicearchive`.

        :param device_id: Provider-assigned device identifier.

        :returns: A :class:`GraphQLRequestBody` for ``deviceArchive``.
    """
    rtnval = build_devicearchive(device_id=device_id)
    return rtnval


__all__ = ["build_devicearchive", "build_devicedelete",
           "DEVICE_ARCHIVE_MUTATION", "DEVICE_DELETE_MUTATION"]
