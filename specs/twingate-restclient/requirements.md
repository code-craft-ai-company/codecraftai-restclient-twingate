# Requirements

## Introduction

The `twingate-restclient` feature is the public face of the
`codecraftai-restclient-twingate` package: a `RestClientBase` subclass that POSTs
GraphQL queries and mutations to the Twingate Admin API. The package consumes the
generated builders + DTOs from `twingate-schema-import`. It implements the
`IVPNControlPlane` Protocol from `codecraftai-interfaces` so consumers can substitute
it transparently, with the asymmetry that Twingate's RBAC model is not flat-ACL —
`apply_acl(...)` performs an idempotent three-phase translation.

---

## Requirements

### Requirement 1: Construct from Credential

**User Story:** As a consumer, I want to construct the client with a typed
credential, so that auth is a closed problem inside the client.

#### Acceptance Criteria

1. WHEN the consumer constructs `TwingateClient(host=..., credential=<TwingateServiceAccountCredential>)` THE SYSTEM SHALL accept the credential and send the API token in the `X-API-KEY` header (no `Authorization` header and no `X-Network-Slug` header).
2. IF the credential is any other `BaseCredential` subclass THEN THE SYSTEM SHALL raise `ConfigurationError` at construction time.
3. THE SYSTEM SHALL derive the GraphQL endpoint URL from the credential's network slug: `https://<slug>.twingate.com/api/graphql/`.

### Requirement 2: IVPNControlPlane Conformance

#### Acceptance Criteria

1. THE SYSTEM SHALL implement every method on `IVPNControlPlane`: `mint_authkey`, `list_devices`, `delete_device`, `apply_acl`.
2. THE SYSTEM SHALL pass `isinstance(client, IVPNControlPlane)` via the runtime-checkable Protocol.
3. THE SYSTEM SHALL document — in the class docstring and per-method docstring — every place where Twingate's surface diverges from the protocol's Tailscale-shaped intent.

### Requirement 3: API Group Surface

**User Story:** As a consumer, I want every Twingate domain exposed as a typed Python method on a logical group.

#### Acceptance Criteria

1. THE SYSTEM SHALL expose groups: `resources`, `groups`, `connectors`, `remote_networks`, `devices`.
2. THE SYSTEM SHALL implement each group as a `RestApiGroup` subclass whose methods consume the generated query/mutation builders from `twingate-schema-import`.
3. THE SYSTEM SHALL accept `aspects: AspectsRest = DEFAULT_TWINGATE_ASPECTS` on every behaviour-bearing call.
4. WHERE the upstream query is paginated THE SYSTEM SHALL expose both `list(...)` (first page) and `iter(...)` (walks all pages via cursor-based paging on the base).

### Requirement 4: Idempotent Three-Phase apply_acl

**User Story:** As a consumer used to Tailscale-shaped flat-ACL JSON, I want
`apply_acl(acl_doc)` to converge to the requested state on Twingate, so that I
don't write provider-specific logic at the call site.

#### Acceptance Criteria

1. WHEN `apply_acl` is invoked THE SYSTEM SHALL parse `acl_doc` as a Tailscale-shaped flat-ACL JSON document.
2. THE SYSTEM SHALL translate the parsed document into a three-phase plan: (a) resources to ensure/update/delete, (b) groups to ensure/update/delete, (c) resource-group assignments to ensure/delete.
2a. THE SYSTEM SHALL NOT delete resources or groups the document does not mention, nor remove assignments involving them, unless the caller passes `prune=True` (decision D35, MYT-177). Without `prune`, only assignments between a resource and a group that the document declares are removed when no rule grants them.
2b. THE SYSTEM SHALL NOT delete Twingate-managed groups (`SYSTEM` / `SYNCED` group types, e.g. `Everyone`), even with `prune=True`.
2c. THE SYSTEM SHALL read the current state from every page of the paginated queries (MYT-101).
3. THE SYSTEM SHALL execute the three phases in order, pausing `mutation_dependency_pause_seconds` between phases.
4. WHEN the same `acl_doc` is applied twice THE SYSTEM SHALL produce zero mutations on the second call (idempotence).
5. IF the parsed document is malformed THEN THE SYSTEM SHALL raise `SemanticError` with the malformation detail and SHALL NOT execute any mutation.
6. THE SYSTEM SHALL document in the docstring that Twingate has no flat-ACL primitive and that this method is a translation, not a faithful representation.

### Requirement 5: Connector-Name → Connector-ID Resolution for mint_authkey

**User Story:** As a consumer used to Tailscale's `mint_authkey(tags=[...])` call,
I want to pass a tag (name) and have it work on Twingate.

#### Acceptance Criteria

1. THE SYSTEM SHALL treat `tags[0]` as the connector name when minting a Twingate connector token.
2. WHEN the connector name resolves uniquely against `connectors.list()` THE SYSTEM SHALL call `connectorGenerateTokens(connectorId=<resolved-id>)`.
3. IF the connector name does not resolve THEN THE SYSTEM SHALL raise an error naming the missing connector and SHALL NOT call the mutation.
4. IF multiple `tags` are provided THEN THE SYSTEM SHALL raise `SemanticError` since Twingate connector tokens are scoped to a single connector.

### Requirement 6: Connector Lifecycle for Provisioned Joins (D80)

**User Story:** As the provisioning engine, I want to create a Twingate Connector for each host I build, get its tokens, and remove it again at destroy, without any pre-made Twingate account objects.

Source: https://www.twingate.com/docs/api (Admin API reference: `remoteNetwork`, `remoteNetworkCreate`, `RemoteNetworkLocation`, `connectorCreate`, `connectorGenerateTokens`, `connectorDelete`, `remoteNetworkDelete`, `RemoteNetwork.connectors` / `resources`, `PageInfo`).

#### Acceptance Criteria

1. THE SYSTEM SHALL look up a Remote Network by name with `remoteNetwork(name: $name)` and SHALL return None when the answer is null or a not-found error.
2. THE SYSTEM SHALL declare the `location` variable of `remoteNetworkCreate` / `remoteNetworkUpdate` as `RemoteNetworkLocation` (AWS, AZURE, GOOGLE_CLOUD, ON_PREMISE, OTHER) and SHALL omit it when not given.
3. THE SYSTEM SHALL page through `RemoteNetwork.connectors` with `after` / `pageInfo { endCursor hasNextPage }`, and SHALL report whether a Remote Network has any resource (`resources(first: 1)`).
4. THE SYSTEM SHALL create a connector with `connectorCreate(remoteNetworkId: ID!, name: String)` and generate its tokens with `connectorGenerateTokens(connectorId: ID!)`. An incomplete token pair SHALL raise an error that contains no token.
5. WHEN `connectorDelete` or `remoteNetworkDelete` reports that the object does not exist (`ok: false` with "does not exist" / "not found", or a not-found GraphQL error) THE SYSTEM SHALL treat the object as deleted. Any other failure SHALL raise.
6. THE SYSTEM SHALL expose the credential's network slug as `TwingateClient.network_slug`.
7. THE SYSTEM SHALL take retry and timeout behaviour from `AspectsTwingate` (D31). The default aspects SHALL NOT re-send a mutation after a read timeout.
8. Connector tokens SHALL NOT appear in log records, exception messages or `response_body` attributes.
9. WHEN the API answers HTTP 429 (60 reads / 20 writes per minute, https://www.twingate.com/docs/api-overview) THE SYSTEM SHALL re-send the request, mutations included (a 429 is refused before it runs). It SHALL wait for the `Retry-After` time when given, otherwise an exponential backoff, within `rate_limit_max_attempts` and `rate_limit_deadline_seconds` (the default aspects retry within a bounded deadline), and then raise `TwingateRateLimitError` stating the attempts and the limits.
10. WHEN the API answers HTTP 401 THE SYSTEM SHALL raise `TwingateAuthError` without re-sending by default (API keys are static), with a message saying what to check and never containing the key. `reauthenticate=True` SHALL allow one re-send.
11. WHEN `connectorGenerateTokens` is refused for lack of permission (HTTP 403 or a permission error) THE SYSTEM SHALL raise `VPNControlPlaneAuthKeyError` naming the required "Read, Write & Provision" key level.
12. A not-found answer SHALL be read as "absent" only when every GraphQL error says not found. A mix with any other error SHALL raise.
13. `apply_acl` SHALL use `resourceAccessAdd(access: [AccessInput!]!, resourceId: ID!)` and `resourceAccessRemove(principalIds: [ID!]!, resourceId: ID!)`. `delete_device` SHALL use `deviceArchive(id: ID!)`.

