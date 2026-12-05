"""
    Tests for the twingate-schema-import introspector:
    - non-200 upstream response -> ConfigurationError
    - GraphQL errors in response -> ConfigurationError
    - successful introspection -> payload returned
    - save_schema computes a stable SHA-256

    All HTTP traffic is mocked with requests-mock.
"""


import os
import sys

from unittest.mock import patch

import requests_mock

from ccai import testbase

from ccai.errors.exceptions import ConfigurationError

from ccai.restclient.twingate._codegen import import_schema
from ccai.restclient.twingate._codegen.import_schema import (
    introspect, INTROSPECTION_QUERY
)


_ENDPOINT = "https://acme.twingate.com/api/graphql/"


# ----------------------------------------------------------------------
# TestIntrospect
# ----------------------------------------------------------------------


def test_non_200_raises_configuration_error() -> None:
    with requests_mock.Mocker() as mock:
        mock.post(_ENDPOINT, status_code=403, text="forbidden")
        with testbase.raises(ConfigurationError):
            introspect(network_slug="acme", api_token="bad")
    return

def test_graphql_errors_raise_configuration_error() -> None:
    with requests_mock.Mocker() as mock:
        mock.post(_ENDPOINT, status_code=200, json={
            "errors": [{"message": "schema introspection disabled"}]})
        with testbase.raises(ConfigurationError):
            introspect(network_slug="acme", api_token="tok")
    return

def test_successful_introspection_returns_payload() -> None:
    schema_payload = {"data": {"__schema": {"types": []}}}
    with requests_mock.Mocker() as mock:
        mock.post(_ENDPOINT, status_code=200, json=schema_payload)
        result = introspect(network_slug="acme", api_token="tok")
    testbase.assert_equal(result, schema_payload)
    return

def test_introspection_sends_the_token_in_x_api_key() -> None:
    # MYT-178 (D36): the Twingate Admin API authenticates with X-API-KEY on
    # the un-versioned endpoint; no Bearer and no X-Network-Slug header.
    schema_payload = {"data": {"__schema": {"types": []}}}
    with requests_mock.Mocker() as mock:
        mock.post(_ENDPOINT, status_code=200, json=schema_payload)
        introspect(network_slug="acme", api_token="tok")
        sent = mock.last_request
    testbase.assert_equal(sent.url, _ENDPOINT)
    testbase.assert_equal(sent.headers["X-API-KEY"], "tok")
    testbase.assert_true("Authorization" not in sent.headers)
    testbase.assert_true("X-Network-Slug" not in sent.headers)
    return

def test_introspection_query_is_a_schema_query() -> None:
    testbase.assert_true("__schema" in INTROSPECTION_QUERY)
    return


# ----------------------------------------------------------------------
# TestMain
# ----------------------------------------------------------------------


def _run_main(*, argv: list, environ: dict) -> dict:
    seen = {}

    def _fake_introspect(*, network_slug, api_token, **kwargs):
        seen["network"] = network_slug
        seen["token"] = api_token
        return {"data": {"__schema": {"types": []}}}

    with patch.object(import_schema, "introspect", _fake_introspect), \
            patch.object(import_schema, "save_schema",
                         lambda *, payload: "0" * 64), \
            patch.object(sys, "argv", ["import_schema"] + argv), \
            patch.dict(os.environ, environ, clear=False):
        import_schema.main()
    return seen


def test_main_reads_the_token_from_the_environment() -> None:
    # MYT-670: the token does not have to be on the command line.
    seen = _run_main(argv=["--network", "acme"],
                     environ={"TWINGATE_API_TOKEN": "env-token"})
    testbase.assert_equal(seen["token"], "env-token")
    testbase.assert_equal(seen["network"], "acme")
    return


def test_main_without_a_token_exits() -> None:
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("TWINGATE_API_TOKEN", None)
        with testbase.raises(SystemExit):
            _run_main(argv=["--network", "acme"], environ={})
    return
