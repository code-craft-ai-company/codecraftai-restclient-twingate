=====================================
Code Craft AI RestClient - Twingate
=====================================

The ``codecraftai-restclient-twingate`` package is a typed, aspect-driven client for the Twingate Admin API. Despite the ``restclient-`` prefix, the upstream API is **GraphQL**, not REST — Twingate publishes a single GraphQL endpoint at ``https://<your-network>.twingate.com/api/graphql/``. The package consumes ``codecraftai-restclient-base`` for HTTP transport (POST, session management, auth header plumbing, aspects-driven retry/timeout) and layers GraphQL query and mutation construction on top.

The package is implemented as of Milestone M3b of the VPN/cloud-provisioning plan. See the ``specs/`` folder for the Kiro-style requirements, design, and task documentation that drives that work.

Highlights
==========

- ``TwingateClient(RestClientBase)`` exposing api groups for ``resources``, ``groups``, ``connectors``, ``remote_networks``, and ``devices``.
- ``IVPNControlPlane`` Protocol conformance via an idempotent three-phase RBAC apply (``apply_acl`` translates Tailscale-shaped flat-ACL JSON into Twingate's resource × group × assignment surface).
- Typed query and mutation builders under ``queries/`` and ``mutations/``, INPUT_OBJECT types under ``inputs/``, and ``SchemaObject`` DTOs under ``model/``.
- API-key auth from ``TwingateServiceAccountCredential`` (the token is sent in the ``X-API-KEY`` header, as the Twingate Admin API requires); endpoint URL derived from the credential's network slug.
- Connector-name → connector-id resolution for ``mint_authkey`` so callers can pass tag-shaped inputs and have them work against Twingate's id-keyed surface.
- Connector lifecycle for account-free joins (D80): ``remote_networks.get_by_name`` / ``create`` / ``delete`` / ``iter_connectors`` / ``has_resources`` and ``connectors.create`` / ``generate_tokens`` / ``delete``, matching the documented Admin API (``remoteNetwork(name:)``, ``remoteNetworkCreate(location: RemoteNetworkLocation, name: String!)``, ``connectorCreate(remoteNetworkId: ID!, name:)``, ``connectorGenerateTokens(connectorId: ID!)``, ``connectorDelete(id: ID!)``, ``remoteNetworkDelete(id: ID!)``; every mutation answers ``{ok, error, entity}``). Deleting an object that no longer exists succeeds, so cleanup can be retried. ``client.network_slug`` is the value a connector needs as ``TWINGATE_NETWORK``. Connector tokens never appear in logs or error messages.
- Retries and timeouts come from ``AspectsTwingate`` (D31). The Admin API allows 60 reads and 20 writes per minute and answers ``429`` beyond that (https://www.twingate.com/docs/api-overview). A 429 is refused before the request runs, so the client re-sends it, mutations included, after the ``Retry-After`` wait or an exponential backoff. The budget is ``rate_limit_max_attempts`` / ``rate_limit_deadline_seconds`` (default 8 attempts within 65 seconds, about one rate window). No other failure re-sends a mutation that may have been delivered. A ``401`` is terminal by default and its error says what to check, because Twingate API keys are static; ``reauthenticate=True`` opts in to one re-send. ``connection_exception_filter`` passes through to ``codecraftai-restclient-base`` (needs ``codecraftai-restclient-base>=1.3.0``).
- API key permissions: ``connectorGenerateTokens`` needs an API key with the **Read, Write & Provision** level ("Provisioning [is required for] Generating Connector tokens and creating Service Keys", https://www.twingate.com/docs/api-overview). A refusal is reported as ``VPNControlPlaneAuthKeyError`` naming that level. Remote network and connector create/delete need at least Read & Write.
- ``apply_acl`` binds groups with the documented ``resourceAccessAdd(access: [AccessInput!]!, resourceId)`` and ``resourceAccessRemove(principalIds: [ID!]!, resourceId)``. ``delete_device`` / ``devices.delete`` archive the device with ``deviceArchive``, because the API has no ``deviceDelete``.
- Replaces the M3-landed ``codecraftai-interop/vpn/twingate/twingatecontrolplane.py``, which becomes a re-export shim for one release cycle after this package ships.

Schema Regeneration
===================

The typed builders and DTOs are **hand-authored** from the documented Twingate GraphQL surface — see the "Codegen Decision" section of ``AGENTS.md``. A maintainer with a live Twingate network can re-sync the checked-in schema snapshot:

.. code-block:: bash

   python -m ccai.restclient.twingate._codegen.import_schema \
       --network <slug> --token <api-token>

This rewrites ``source/packages/ccai/restclient/twingate/_spec/schema.json`` and ``_spec/schema.sha256``. The emitter in ``_codegen/emitter.py`` can then validate or extend the hand-authored ``model/`` / ``inputs/`` modules. On a non-200 response or GraphQL ``errors`` the importer raises ``ConfigurationError`` and leaves the checked-in schema untouched.

Repository Structure
====================

- ``development/`` - Runtime environment scripts.
- ``repository-setup/`` - Repository homing and setup scripts.
- ``source/packages/ccai/restclient/twingate/`` - Package source code (lands in M3b).
- ``source/testroots/testbase/ccai/tests/restclient/twingate/`` - TestBase test roots (lands in M3b).
- ``specs/`` - Requirements, design, and task documentation (Kiro-style).
- ``userguide/`` - Standards, conventions, and documentation.

Environment Setup
=================

When working in a Codex container:

.. code-block:: bash

   ./development/setup-agent-container

For local development:

.. code-block:: bash

   ./repository-setup/rehome-repository
   ./development/setup-environment

Running Tests
=============

Tests land in Milestone M3b. Once source code is in place:

.. code-block:: bash

   source .venv/bin/activate
   testbase testing run --root ./source/testroots/testbase --includes=testbase.ccai.tests

Standards and Conventions
=========================

- Naming conventions: ``userguide/10-02-naming-conventions.rst``
- Code organization: ``userguide/10-01-code-organization.rst``
- Coding standards: ``userguide/10-00-coding-standards.rst``

Additional Resources
====================

- User guide entry point: ``userguide/userguide.rst``
- Codegen decision rule: workspace ``PLAN-VPN-AND-CLOUD-PROVISIONING.md`` §9.2a
