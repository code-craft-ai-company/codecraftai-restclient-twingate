"""
    Tests for the twingate-restclient three-phase idempotent apply_acl:
    - happy-path three-phase apply against a stateful fake server
    - second-apply idempotence (zero mutations)
    - input order-independence
    - malformed input -> SemanticError, no mutation runs

    Hypothesis property tests cover idempotence and order-independence.
"""

import copy

from ccai import testbase

from ccai.testbase.properties import given
from ccai.testbase.properties import strategies as st

from ccai.errors.exceptions import SemanticError

from ccai.restclient.twingate.acltranslator.parser import (
    parse_acl_document
)
from ccai.restclient.twingate.acltranslator.differ import build_apply_plan
from ccai.restclient.twingate.twingateclient import TwingateClient

from .twingatetestsupport import (
    make_credential, no_pause_aspects
)
from .fakegraphqlserver import (
    FakeGraphQLServer
)


def _make_acl_client(server: FakeGraphQLServer) -> TwingateClient:
    client = TwingateClient(credential=make_credential())
    client._session = server
    return client


def _sample_acl() -> dict:
    rtnval = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": {
            "db": "db.acme.internal",
            "web": "web.acme.internal",
        },
        "groups": {
            "engineering": ["alice"],
            "ops": ["bob"],
        },
        "acls": [
            {"action": "accept", "src": ["engineering"],
             "dst": ["db:5432", "web:443"]},
            {"action": "accept", "src": ["ops"], "dst": ["db"]},
        ],
    }
    return rtnval


# ----------------------------------------------------------------------
# TestApplyAclHappyPath
# ----------------------------------------------------------------------


def test_three_phase_apply_on_empty_network() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)

    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())

    # 2 resources + 2 groups + 3 assignment edges.
    resource_creates = server.mutation_operations.count("ResourceCreate")
    group_creates = server.mutation_operations.count("GroupCreate")
    access_adds = server.mutation_operations.count("ResourceAccessAdd")
    testbase.assert_equal(resource_creates, 2)
    testbase.assert_equal(group_creates, 2)
    testbase.assert_equal(access_adds, 3)
    return

def test_phase_order_resources_then_groups_then_edges() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)
    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())

    ops = server.mutation_operations
    last_resource = max(
        i for i, o in enumerate(ops) if o == "ResourceCreate")
    first_group = min(
        i for i, o in enumerate(ops) if o == "GroupCreate")
    last_group = max(
        i for i, o in enumerate(ops) if o == "GroupCreate")
    first_edge = min(
        i for i, o in enumerate(ops) if o == "ResourceAccessAdd")
    testbase.assert_lessthan(last_resource, first_group)
    testbase.assert_lessthan(last_group, first_edge)
    return

def test_update_phase_on_address_change() -> None:
    server = FakeGraphQLServer()
    server.seed_resource(
        name="db", address="OLD.address", remote_network_id="RN1")
    client = _make_acl_client(server)

    acl = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": {"db": "db.acme.internal"},
        "groups": {}, "acls": [],
    }
    client.apply_acl(acl_doc=acl, aspects=no_pause_aspects())
    testbase.assert_equal(
        server.mutation_operations.count("ResourceUpdate"), 1)
    testbase.assert_equal(
        server.mutation_operations.count("ResourceCreate"), 0)
    return

def test_delete_phase_for_undesired_resource() -> None:
    # Pruning is opt-in (D35, MYT-177).
    server = FakeGraphQLServer()
    server.seed_resource(
        name="stale", address="stale.local", remote_network_id="RN1")
    client = _make_acl_client(server)

    acl = {"twingate": {"remote_network_id": "RN1"},
           "hosts": {}, "groups": {}, "acls": []}
    client.apply_acl(acl_doc=acl, prune=True, aspects=no_pause_aspects())
    testbase.assert_equal(
        server.mutation_operations.count("ResourceDelete"), 1)
    return

def test_undesired_resource_and_group_are_kept_by_default() -> None:
    # MYT-177: without prune=True nothing the document omits is deleted.
    server = FakeGraphQLServer()
    server.seed_resource(
        name="stale", address="stale.local", remote_network_id="RN1")
    server.seed_group(name="contractors")
    client = _make_acl_client(server)

    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())
    testbase.assert_equal(
        server.mutation_operations.count("ResourceDelete"), 0)
    testbase.assert_equal(
        server.mutation_operations.count("GroupDelete"), 0)
    return

def test_builtin_group_is_never_deleted() -> None:
    # MYT-177: SYSTEM / SYNCED groups belong to Twingate, even when pruning.
    server = FakeGraphQLServer()
    server.seed_group(name="Everyone", group_type="SYSTEM")
    server.seed_group(name="idp-sales", group_type="SYNCED")
    server.seed_group(name="contractors", group_type="MANUAL")
    client = _make_acl_client(server)

    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())
    testbase.assert_equal(
        server.mutation_operations.count("GroupDelete"), 0)

    server.mutation_operations.clear()
    client.apply_acl(acl_doc=_sample_acl(), prune=True,
                     aspects=no_pause_aspects())
    # Only the administrator-created group goes.
    testbase.assert_equal(
        server.mutation_operations.count("GroupDelete"), 1)
    remaining = sorted(group["name"] for group in server._groups.values())
    testbase.assert_equal(
        remaining, ["Everyone", "engineering", "idp-sales", "ops"])
    return

def test_unmanaged_assignment_is_kept_by_default() -> None:
    # MYT-177: an assignment to a group the document does not declare is
    # left alone; one between declared objects that no rule grants goes.
    server = FakeGraphQLServer()
    db_id = server.seed_resource(
        name="db", address="db.acme.internal", remote_network_id="RN1")
    everyone_id = server.seed_group(name="Everyone", group_type="SYSTEM")
    eng_id = server.seed_group(name="engineering")
    server.seed_assignment(group_id=everyone_id, resource_id=db_id)
    server.seed_assignment(group_id=eng_id, resource_id=db_id)
    client = _make_acl_client(server)

    acl = {"twingate": {"remote_network_id": "RN1"},
           "hosts": {"db": "db.acme.internal"},
           "groups": {"engineering": []}, "acls": []}
    client.apply_acl(acl_doc=acl, aspects=no_pause_aspects())
    testbase.assert_equal(
        server.mutation_operations.count("ResourceAccessRemove"), 1)
    testbase.assert_true((everyone_id, db_id) in server._assignments)
    testbase.assert_true((eng_id, db_id) not in server._assignments)

    server.mutation_operations.clear()
    client.apply_acl(acl_doc=acl, prune=True, aspects=no_pause_aspects())
    testbase.assert_true((everyone_id, db_id) not in server._assignments)
    return


# ----------------------------------------------------------------------
# TestApplyAclIdempotence
# ----------------------------------------------------------------------


def test_second_apply_issues_zero_mutations() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)

    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())
    first_count = len(server.mutation_operations)
    testbase.assert_greater(first_count, 0)

    server.mutation_operations.clear()
    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return


class _PagingGraphQLServer(FakeGraphQLServer):
    """
        FakeGraphQLServer that answers ListResources / ListGroups one item
        per page, honouring the ``after`` cursor, as a large network would.
    """

    def _dispatch(self, *, operation: str, variables: dict) -> dict:
        full = super()._dispatch(operation=operation, variables=variables)
        if operation not in ("ListResources", "ListGroups"):
            return full

        key = "resources" if operation == "ListResources" else "groups"
        edges = full["data"][key]["edges"]
        after = variables.get("after") if variables else None
        index = 0 if after is None else int(after)
        has_next = index + 1 < len(edges)
        end_cursor = None
        if has_next:
            end_cursor = str(index + 1)
        rtnval = {"data": {key: {
            "edges": edges[index:index + 1],
            "pageInfo": {"hasNextPage": has_next, "endCursor": end_cursor}}}}
        return rtnval


def test_second_apply_on_multi_page_network_issues_zero_mutations() -> None:
    # MYT-101: the diff reads every page of existing state.
    server = _PagingGraphQLServer()
    client = _make_acl_client(server)

    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())
    server.mutation_operations.clear()

    client.apply_acl(acl_doc=_sample_acl(), aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return


# ----------------------------------------------------------------------
# TestApplyAclOrderIndependence
# ----------------------------------------------------------------------


def test_input_order_does_not_change_final_state() -> None:
    server_a = FakeGraphQLServer()
    client_a = _make_acl_client(server_a)
    client_a.apply_acl(
        acl_doc=_sample_acl(), aspects=no_pause_aspects())

    # Reverse every list/dict ordering in the document.
    shuffled = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": {
            "web": "web.acme.internal",
            "db": "db.acme.internal",
        },
        "groups": {
            "ops": ["bob"],
            "engineering": ["alice"],
        },
        "acls": [
            {"action": "accept", "src": ["ops"], "dst": ["db"]},
            {"action": "accept", "src": ["engineering"],
             "dst": ["web:443", "db:5432"]},
        ],
    }
    server_b = FakeGraphQLServer()
    client_b = _make_acl_client(server_b)
    client_b.apply_acl(
        acl_doc=shuffled, aspects=no_pause_aspects())

    testbase.assert_equal(
        sorted(server_a.mutation_operations),
        sorted(server_b.mutation_operations))
    return


# ----------------------------------------------------------------------
# TestApplyAclMalformed
# ----------------------------------------------------------------------


def test_none_acl_raises_semantic_error() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)
    with testbase.raises(SemanticError):
        client.apply_acl(acl_doc=None, aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return

def test_non_dict_acl_raises() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)
    with testbase.raises(SemanticError):
        client.apply_acl(
            acl_doc=["not", "a", "dict"], aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return

def test_acl_referencing_undeclared_host_raises() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)
    acl = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": {"db": "db.local"},
        "groups": {"eng": []},
        "acls": [{"action": "accept", "src": ["eng"],
                  "dst": ["ghost"]}],
    }
    with testbase.raises(SemanticError):
        client.apply_acl(acl_doc=acl, aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return

def test_acl_referencing_undeclared_group_raises() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)
    acl = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": {"db": "db.local"},
        "groups": {},
        "acls": [{"action": "accept", "src": ["ghostgroup"],
                  "dst": ["db"]}],
    }
    with testbase.raises(SemanticError):
        client.apply_acl(acl_doc=acl, aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return

def test_group_prefixed_src_is_accepted() -> None:
    # MYT-100: the canonical Tailscale spelling 'group:<name>' contains a
    # colon that is not a port selector.
    doc = {"hosts": {"web": "10.0.0.5", "tagged": "10.0.0.6"},
           "groups": {"group:eng": ["a@x.com"]},
           "acls": [{"action": "accept", "src": ["group:eng"],
                     "dst": ["web:443", "tagged:*", "web:80-90,8080"]}]}
    desired = parse_acl_document(acl_doc=doc, default_remote_network_id="rn1")
    testbase.assert_equal(
        [(edge.group_name, edge.resource_name) for edge in desired.edges],
        [("group:eng", "tagged"), ("group:eng", "web")])
    return

def test_dst_name_containing_a_colon_is_kept() -> None:
    # MYT-100: only a port selector is stripped from a dst token.
    doc = {"hosts": {"tag:web": "10.0.0.5"},
           "groups": {"group:eng": []},
           "acls": [{"action": "accept", "src": ["group:eng"],
                     "dst": ["tag:web", "tag:web:22"]}]}
    desired = parse_acl_document(acl_doc=doc, default_remote_network_id="rn1")
    testbase.assert_equal(
        [edge.resource_name for edge in desired.edges], ["tag:web"])
    return

def test_malformed_hosts_block_raises() -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)
    acl = {"hosts": "should-be-a-mapping", "groups": {}, "acls": []}
    with testbase.raises(SemanticError):
        client.apply_acl(acl_doc=acl, aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return


# ----------------------------------------------------------------------
# Property tests (hypothesis)
# ----------------------------------------------------------------------


_HOST_NAMES = ["db", "web", "cache", "api", "queue"]
_GROUP_NAMES = ["eng", "ops", "sec", "data"]


def _acl_strategy():
    host_subset = st.lists(
        st.sampled_from(_HOST_NAMES), min_size=1, max_size=4, unique=True)
    group_subset = st.lists(
        st.sampled_from(_GROUP_NAMES), min_size=1, max_size=3, unique=True)
    return st.builds(_build_acl_doc, host_subset, group_subset)


def _build_acl_doc(hosts: list, groups: list) -> dict:
    rtnval = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": {h: f"{h}.acme.internal" for h in hosts},
        "groups": {g: [] for g in groups},
        "acls": [
            {"action": "accept", "src": [groups[0]],
             "dst": [hosts[0]]},
        ],
    }
    return rtnval


# ----------------------------------------------------------------------
# TestApplyAclProperties
# ----------------------------------------------------------------------


@given(_acl_strategy(), constraints={"max_examples": 60})
def test_apply_is_idempotent(acl_doc: dict) -> None:
    server = FakeGraphQLServer()
    client = _make_acl_client(server)

    client.apply_acl(
        acl_doc=copy.deepcopy(acl_doc), aspects=no_pause_aspects())
    server.mutation_operations.clear()
    client.apply_acl(
        acl_doc=copy.deepcopy(acl_doc), aspects=no_pause_aspects())
    testbase.assert_equal(server.mutation_operations, [])
    return

@given(_acl_strategy(), constraints={"max_examples": 60})
def test_apply_is_order_independent(acl_doc: dict) -> None:
    # Build a re-ordered variant: reverse hosts, groups, and the
    # dst list inside the single rule.
    reordered = {
        "twingate": {"remote_network_id": "RN1"},
        "hosts": dict(reversed(list(acl_doc["hosts"].items()))),
        "groups": dict(reversed(list(acl_doc["groups"].items()))),
        "acls": acl_doc["acls"],
    }

    server_a = FakeGraphQLServer()
    client_a = _make_acl_client(server_a)
    client_a.apply_acl(
        acl_doc=copy.deepcopy(acl_doc), aspects=no_pause_aspects())

    server_b = FakeGraphQLServer()
    client_b = _make_acl_client(server_b)
    client_b.apply_acl(
        acl_doc=reordered, aspects=no_pause_aspects())

    testbase.assert_equal(
        sorted(server_a.mutation_operations),
        sorted(server_b.mutation_operations))
    return

@given(_acl_strategy(), constraints={"max_examples": 60})
def test_differ_plan_empty_when_state_matches(
        acl_doc: dict) -> None:
    # Parsing the same document twice and diffing the second parse
    # against the first parse's projected state yields no mutations.
    desired = parse_acl_document(
        acl_doc=acl_doc, default_remote_network_id="RN1")

    from ccai.restclient.twingate.model.twingateresource import (
        TwingateResource
    )
    from ccai.restclient.twingate.model.twingategroup import (
        TwingateGroup
    )

    current_resources = [
        TwingateResource(
            resource_id=f"R{i}", name=r.name, address=r.address,
            remote_network_id=r.remote_network_id, protocols={})
        for i, r in enumerate(desired.resources)]
    current_groups = [
        TwingateGroup(group_id=f"G{i}", name=g.name, user_ids=[])
        for i, g in enumerate(desired.groups)]

    plan = build_apply_plan(
        desired=desired,
        current_resources=current_resources,
        current_groups=current_groups,
        current_edges=desired.edges)
    testbase.assert_true(plan.is_empty())
    return
