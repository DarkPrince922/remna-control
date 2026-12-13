# Remnawave 3.4.5 API

218 операций и 309 схем из официального OpenAPI.

Источник: https://hub.docker.com/r/remnawave/backend/tags?name=3.4.5 (release image OpenAPI layer sha256:2dbb345ce6e3745902f71e07f66286fe3c25e2f7133e9b521e12d3a5749efe72)

Типы запросов и ответов доступны через `remnawave_api_reference` и в версионном JSON рядом с этим файлом.

## API Tokens

- `GET /api/tokens` — `ApiTokensController_getApiTokens`
- `POST /api/tokens` — `ApiTokensController_createApiToken`
- `GET /api/tokens/scopes` — `ApiTokensController_getScopes`
- `DELETE /api/tokens/{uuid}` — `ApiTokensController_deleteApiToken`

## Auth

- `POST /api/auth/login` — `AuthController_login`
- `POST /api/auth/oauth2/authorize` — `AuthController_oauth2Authorize`
- `POST /api/auth/oauth2/callback` — `AuthController_oauth2Callback`
- `GET /api/auth/passkey/authentication/options` — `AuthController_passkeyAuthenticationOptions`
- `POST /api/auth/passkey/authentication/verify` — `AuthController_passkeyAuthenticationVerify`
- `POST /api/auth/register` — `AuthController_register`
- `GET /api/auth/status` — `AuthController_getStatus`

## Bandwidth Stats

- `GET /api/bandwidth-stats/internal-squads/{squadUuid}/users/{userId}/usage` — `InternalSquadStatsController_getInternalSquadUserUsage`
- `GET /api/bandwidth-stats/internal-squads/{uuid}/usage` — `InternalSquadStatsController_getInternalSquadUsage`
- `GET /api/bandwidth-stats/nodes` — `NodesUsageHistoryController_getStatsNodesUsage`
- `POST /api/bandwidth-stats/nodes/usage` — `BandwidthStatsNodesController_getNodeUsage`
- `POST /api/bandwidth-stats/nodes/users` — `BandwidthStatsNodesController_getStatsNodesUsersUsage`
- `GET /api/bandwidth-stats/nodes/{uuid}/users` — `BandwidthStatsNodesController_getStatsNodeUsersUsage`
- `GET /api/bandwidth-stats/users/{userId}` — `BandwidthStatsUsersController_getStatsNodesUsage`

## Config Profiles

- `GET /api/config-profiles` — `ConfigProfileController_getConfigProfiles`
- `PATCH /api/config-profiles` — `ConfigProfileController_updateConfigProfile`
- `POST /api/config-profiles` — `ConfigProfileController_createConfigProfile`
- `POST /api/config-profiles/actions/reorder` — `ConfigProfileController_reorderConfigProfiles`
- `GET /api/config-profiles/inbounds` — `ConfigProfileController_getAllInbounds`
- `GET /api/config-profiles/tags` — `ConfigProfileController_getTags`
- `PATCH /api/config-profiles/tags` — `ConfigProfileController_setTags`
- `DELETE /api/config-profiles/{uuid}` — `ConfigProfileController_deleteConfigProfileByUuid`
- `GET /api/config-profiles/{uuid}` — `ConfigProfileController_getConfigProfileByUuid`
- `GET /api/config-profiles/{uuid}/computed-config` — `ConfigProfileController_getComputedConfigProfileByUuid`
- `GET /api/config-profiles/{uuid}/inbounds` — `ConfigProfileController_getInboundsByProfileUuid`

## Connections

- `GET /api/connections/by-node/{jobId}` — `ConnectionsController_connectionsByNodeResult`
- `POST /api/connections/by-node/{nodeUuid}` — `ConnectionsController_connectionsByNode`
- `GET /api/connections/by-user/{jobId}` — `ConnectionsController_connectionsByUserResult`
- `POST /api/connections/by-user/{userId}` — `ConnectionsController_connectionsByUser`
- `POST /api/connections/drop` — `ConnectionsController_dropConnections`
- `GET /api/connections/geocheck/{jobId}` — `ConnectionsController_geocheckByNodeResult`
- `POST /api/connections/geocheck/{nodeUuid}` — `ConnectionsController_geocheckByNode`

## External Squads

- `GET /api/external-squads` — `ExternalSquadController_getExternalSquads`
- `PATCH /api/external-squads` — `ExternalSquadController_updateExternalSquad`
- `POST /api/external-squads` — `ExternalSquadController_createExternalSquad`
- `POST /api/external-squads/actions/reorder` — `ExternalSquadController_reorderExternalSquads`
- `GET /api/external-squads/tags` — `ExternalSquadController_getTags`
- `PATCH /api/external-squads/tags` — `ExternalSquadController_setTags`
- `DELETE /api/external-squads/{uuid}` — `ExternalSquadController_deleteExternalSquad`
- `GET /api/external-squads/{uuid}` — `ExternalSquadController_getExternalSquadByUuid`
- `POST /api/external-squads/{uuid}/bulk-actions/add-users` — `ExternalSquadController_addUsersToExternalSquad`
- `DELETE /api/external-squads/{uuid}/bulk-actions/remove-users` — `ExternalSquadController_removeUsersFromExternalSquad`

## HWID User Devices

- `GET /api/hwid/devices` — `HwidUserDevicesController_getAllUsers`
- `POST /api/hwid/devices` — `HwidUserDevicesController_createUserHwidDevice`
- `POST /api/hwid/devices/delete` — `HwidUserDevicesController_deleteUserHwidDevice`
- `POST /api/hwid/devices/delete-all` — `HwidUserDevicesController_deleteAllUserHwidDevices`
- `GET /api/hwid/devices/stats` — `HwidUserDevicesController_getHwidDevicesStats`
- `GET /api/hwid/devices/top-users` — `HwidUserDevicesController_getTopUsersByHwidDevices`
- `GET /api/hwid/devices/{userId}` — `HwidUserDevicesController_getUserHwidDevices`

## Hosts

- `GET /api/hosts` — `HostsController_getHosts`
- `PATCH /api/hosts` — `HostsController_updateHost`
- `POST /api/hosts` — `HostsController_createHost`
- `POST /api/hosts/actions/clone` — `HostsController_cloneHost`
- `POST /api/hosts/actions/reorder` — `HostsController_reorderHosts`
- `GET /api/hosts/tags` — `HostsController_getHostsTags`
- `DELETE /api/hosts/{uuid}` — `HostsController_deleteHost`
- `GET /api/hosts/{uuid}` — `HostsController_getOneHost`

## Hosts Bulk Actions

- `POST /api/hosts/bulk/delete` — `HostsBulkActionsController_deleteHosts`
- `POST /api/hosts/bulk/disable` — `HostsBulkActionsController_disableHosts`
- `POST /api/hosts/bulk/enable` — `HostsBulkActionsController_enableHosts`
- `PATCH /api/hosts/bulk/update` — `HostsBulkActionsController_setPortToHosts`

## Infra Billing

- `GET /api/infra-billing/history` — `InfraBillingController_getInfraBillingRecords`
- `POST /api/infra-billing/history` — `InfraBillingController_createInfraBillingRecord`
- `DELETE /api/infra-billing/history/{uuid}` — `InfraBillingController_deleteInfraBillingRecord`
- `GET /api/infra-billing/nodes` — `InfraBillingController_getBillingNodes`
- `PATCH /api/infra-billing/nodes` — `InfraBillingController_updateInfraBillingNode`
- `POST /api/infra-billing/nodes` — `InfraBillingController_createInfraBillingNode`
- `DELETE /api/infra-billing/nodes/{uuid}` — `InfraBillingController_deleteInfraBillingNode`
- `GET /api/infra-billing/providers` — `InfraBillingController_getInfraProviders`
- `PATCH /api/infra-billing/providers` — `InfraBillingController_updateInfraProvider`
- `POST /api/infra-billing/providers` — `InfraBillingController_createInfraProvider`
- `DELETE /api/infra-billing/providers/{uuid}` — `InfraBillingController_delteInfraProvider`
- `GET /api/infra-billing/providers/{uuid}` — `InfraBillingController_getInfraProvider`

## Internal Squads

- `GET /api/internal-squads` — `InternalSquadController_getInternalSquads`
- `PATCH /api/internal-squads` — `InternalSquadController_updateInternalSquad`
- `POST /api/internal-squads` — `InternalSquadController_createInternalSquad`
- `POST /api/internal-squads/actions/reorder` — `InternalSquadController_reorderInternalSquads`
- `GET /api/internal-squads/tags` — `InternalSquadController_getTags`
- `PATCH /api/internal-squads/tags` — `InternalSquadController_setTags`
- `DELETE /api/internal-squads/{uuid}` — `InternalSquadController_deleteInternalSquad`
- `GET /api/internal-squads/{uuid}` — `InternalSquadController_getInternalSquadByUuid`
- `GET /api/internal-squads/{uuid}/accessible-nodes` — `InternalSquadController_getInternalSquadAccessibleNodes`
- `POST /api/internal-squads/{uuid}/bulk-actions/add-many-users` — `InternalSquadController_addManyUsersToInternalSquad`
- `POST /api/internal-squads/{uuid}/bulk-actions/add-users` — `InternalSquadController_addUsersToInternalSquad`
- `DELETE /api/internal-squads/{uuid}/bulk-actions/remove-many-users` — `InternalSquadController_removeManyUsersFromInternalSquad`
- `DELETE /api/internal-squads/{uuid}/bulk-actions/remove-users` — `InternalSquadController_removeUsersFromInternalSquad`
- `GET /api/internal-squads/{uuid}/usage` — `InternalSquadController_getInternalSquadUsage`

## Keygen

- `GET /api/keygen` — `KeygenController_generateKey`

## Metadata

- `GET /api/metadata/node/{uuid}` — `MetadataController_getNodeMetadata`
- `PUT /api/metadata/node/{uuid}` — `MetadataController_upsertNodeMetadata`
- `GET /api/metadata/user/{userId}` — `MetadataController_getUserMetadata`
- `PUT /api/metadata/user/{userId}` — `MetadataController_upsertUserMetadata`

## Node Integrations

- `GET /api/node-integrations` — `NodeIntegrationController_getAllIntegrations`
- `PATCH /api/node-integrations` — `NodeIntegrationController_updateIntegration`
- `POST /api/node-integrations` — `NodeIntegrationController_createIntegration`
- `DELETE /api/node-integrations/{uuid}` — `NodeIntegrationController_deleteIntegration`
- `GET /api/node-integrations/{uuid}` — `NodeIntegrationController_getIntegrationByUuid`

## Node Plugins

- `GET /api/node-plugins` — `NodePluginController_getAllConfigs`
- `PATCH /api/node-plugins` — `NodePluginController_updateConfig`
- `POST /api/node-plugins` — `NodePluginController_createConfig`
- `POST /api/node-plugins/actions/clone` — `NodePluginController_cloneNodePlugin`
- `POST /api/node-plugins/actions/reorder` — `NodePluginController_reorderNodePlugins`
- `POST /api/node-plugins/actions/sync` — `NodePluginController_syncNodePlugin`
- `POST /api/node-plugins/executor` — `NodePluginController_pluginExecutor`
- `DELETE /api/node-plugins/shared-lists` — `NodePluginController_deleteSharedList`
- `GET /api/node-plugins/shared-lists` — `NodePluginController_getAllSharedLists`
- `PATCH /api/node-plugins/shared-lists` — `NodePluginController_updateSharedList`
- `POST /api/node-plugins/shared-lists` — `NodePluginController_createSharedList`
- `POST /api/node-plugins/shared-lists/actions/sync` — `NodePluginController_syncSharedList`
- `GET /api/node-plugins/shared-lists/by-name` — `NodePluginController_getSharedListByName`
- `GET /api/node-plugins/tags` — `NodePluginController_getTags`
- `PATCH /api/node-plugins/tags` — `NodePluginController_setTags`
- `GET /api/node-plugins/torrent-blocker` — `TorrentBlockerReportsController_getTorrentBlockerReports`
- `GET /api/node-plugins/torrent-blocker/stats` — `TorrentBlockerReportsController_getTorrentBlockerReportsStats`
- `DELETE /api/node-plugins/torrent-blocker/truncate` — `TorrentBlockerReportsController_truncateTorrentBlockerReports`
- `DELETE /api/node-plugins/{uuid}` — `NodePluginController_deleteConfig`
- `GET /api/node-plugins/{uuid}` — `NodePluginController_getConfigByUuid`

## Nodes

- `GET /api/nodes` — `NodesController_getNodes`
- `PATCH /api/nodes` — `NodesController_updateNode`
- `POST /api/nodes` — `NodesController_createNode`
- `POST /api/nodes/actions/reorder` — `NodesController_reorderNodes`
- `POST /api/nodes/actions/restart-all` — `NodesController_restartAllNodes`
- `POST /api/nodes/bulk-actions` — `NodesController_bulkNodesActions`
- `POST /api/nodes/bulk-actions/profile-modification` — `NodesController_profileModification`
- `POST /api/nodes/bulk-actions/update` — `NodesController_bulkNodesUpdate`
- `GET /api/nodes/tags` — `NodesController_getNodesTags`
- `DELETE /api/nodes/{uuid}` — `NodesController_deleteNode`
- `GET /api/nodes/{uuid}` — `NodesController_getNode`
- `POST /api/nodes/{uuid}/actions/disable` — `NodesController_disableNode`
- `POST /api/nodes/{uuid}/actions/enable` — `NodesController_enableNode`
- `POST /api/nodes/{uuid}/actions/reset-traffic` — `NodesController_resetNodeTraffic`
- `POST /api/nodes/{uuid}/actions/restart` — `NodesController_restartNode`

## Passkeys

- `DELETE /api/passkeys` — `PasskeyController_deletePasskey`
- `GET /api/passkeys` — `PasskeyController_getActivePasskeys`
- `PATCH /api/passkeys` — `PasskeyController_updatePasskey`
- `GET /api/passkeys/registration/options` — `PasskeyController_passkeyRegistrationOptions`
- `POST /api/passkeys/registration/verify` — `PasskeyController_passkeyRegistrationVerify`

## Remnawave Settings

- `GET /api/remnawave-settings` — `RemnawaveSettingsController_getSettings`
- `PATCH /api/remnawave-settings` — `RemnawaveSettingsController_updateSettings`

## Snippets

- `DELETE /api/snippets` — `SnippetsController_deleteSnippetByName`
- `GET /api/snippets` — `SnippetsController_getSnippets`
- `PATCH /api/snippets` — `SnippetsController_updateSnippet`
- `POST /api/snippets` — `SnippetsController_createSnippet`
- `POST /api/snippets/actions/sync` — `SnippetsController_syncSnippet`

## Subscription Page Configs

- `GET /api/subscription-page-configs` — `SubscriptionPageConfigController_getAllConfigs`
- `PATCH /api/subscription-page-configs` — `SubscriptionPageConfigController_updateConfig`
- `POST /api/subscription-page-configs` — `SubscriptionPageConfigController_createConfig`
- `POST /api/subscription-page-configs/actions/clone` — `SubscriptionPageConfigController_cloneSubscriptionPageConfig`
- `POST /api/subscription-page-configs/actions/reorder` — `SubscriptionPageConfigController_reorderSubscriptionPageConfigs`
- `GET /api/subscription-page-configs/tags` — `SubscriptionPageConfigController_getTags`
- `PATCH /api/subscription-page-configs/tags` — `SubscriptionPageConfigController_setTags`
- `DELETE /api/subscription-page-configs/{uuid}` — `SubscriptionPageConfigController_deleteConfig`
- `GET /api/subscription-page-configs/{uuid}` — `SubscriptionPageConfigController_getConfigByUuid`

## Subscription Request History

- `GET /api/subscription-request-history` — `UserSubscriptionRequestHistoryController_getSubscriptionRequestHistory`
- `GET /api/subscription-request-history/stats` — `UserSubscriptionRequestHistoryController_getSubscriptionRequestHistoryStats`

## Subscription Settings

- `GET /api/subscription-settings` — `SubscriptionSettingsController_getSettings`
- `PATCH /api/subscription-settings` — `SubscriptionSettingsController_updateSettings`

## Subscription Template

- `GET /api/subscription-templates` — `SubscriptionTemplateController_getAllTemplates`
- `PATCH /api/subscription-templates` — `SubscriptionTemplateController_updateTemplate`
- `POST /api/subscription-templates` — `SubscriptionTemplateController_createTemplate`
- `POST /api/subscription-templates/actions/reorder` — `SubscriptionTemplateController_reorderSubscriptionTemplates`
- `GET /api/subscription-templates/tags` — `SubscriptionTemplateController_getTags`
- `PATCH /api/subscription-templates/tags` — `SubscriptionTemplateController_setTags`
- `DELETE /api/subscription-templates/{uuid}` — `SubscriptionTemplateController_deleteTemplate`
- `GET /api/subscription-templates/{uuid}` — `SubscriptionTemplateController_getTemplateByUuid`

## System

- `GET /api/system/configuration` — `SystemController_getConfiguration`
- `GET /api/system/health` — `SystemController_getRemnawaveHealth`
- `GET /api/system/metadata` — `SystemController_getMetadata`
- `GET /api/system/nodes/metrics` — `SystemController_getNodesMetrics`
- `GET /api/system/stats` — `SystemController_getStats`
- `GET /api/system/stats/bandwidth` — `SystemController_getBandwidthStats`
- `GET /api/system/stats/digest` — `SystemController_getStatsDigest`
- `GET /api/system/stats/http` — `SystemController_getHttpStats`
- `GET /api/system/stats/nodes` — `SystemController_getNodesStatistics`
- `GET /api/system/stats/recap` — `SystemController_getRecap`
- `POST /api/system/testers/srr-matcher` — `SystemController_debugSrrMatcher`
- `GET /api/system/tools/x25519/generate` — `SystemController_getX25519Keypairs`

## Users

- `GET /api/users` — `UsersController_getUsers`
- `PATCH /api/users` — `UsersController_updateUser`
- `POST /api/users` — `UsersController_createUser`
- `GET /api/users/by-short-uuid/{shortUuid}` — `UsersController_getUserByShortUuid`
- `GET /api/users/by-username/{username}` — `UsersController_getUserByUsername`
- `POST /api/users/resolve` — `UsersController_resolveUser`
- `GET /api/users/stream` — `UsersController_getUsersStream`
- `GET /api/users/tags` — `UsersController_getUsersTags`
- `DELETE /api/users/{userId}` — `UsersController_deleteUser`
- `GET /api/users/{userId}` — `UsersController_getUserById`
- `GET /api/users/{userId}/accessible-nodes` — `UsersController_getUserAccessibleNodes`
- `POST /api/users/{userId}/actions/disable` — `UsersController_disableUser`
- `POST /api/users/{userId}/actions/enable` — `UsersController_enableUser`
- `POST /api/users/{userId}/actions/extend` — `UsersController_extendUserExpirationDate`
- `POST /api/users/{userId}/actions/reset-traffic` — `UsersController_resetUserTraffic`
- `POST /api/users/{userId}/actions/revoke` — `UsersController_revokeUserSubscription`
- `GET /api/users/{userId}/subscription-request-history` — `UsersController_getUserSubscriptionRequestHistory`

## Users Bulk Actions

- `POST /api/users/bulk/all/extend-expiration-date` — `UsersBulkActionsController_bulkAllExtendExpirationDate`
- `POST /api/users/bulk/all/reset-traffic` — `UsersBulkActionsController_bulkAllResetUserTraffic`
- `POST /api/users/bulk/all/update` — `UsersBulkActionsController_bulkUpdateAllUsers`
- `POST /api/users/bulk/delete` — `UsersBulkActionsController_bulkDeleteUsers`
- `POST /api/users/bulk/delete-by-status` — `UsersBulkActionsController_bulkDeleteUsersByStatus`
- `POST /api/users/bulk/extend-expiration-date` — `UsersBulkActionsController_bulkExtendExpirationDate`
- `POST /api/users/bulk/reset-traffic` — `UsersBulkActionsController_bulkResetUserTraffic`
- `POST /api/users/bulk/revoke-subscription` — `UsersBulkActionsController_bulkRevokeUsersSubscription`
- `POST /api/users/bulk/update` — `UsersBulkActionsController_bulkUpdateUsers`
- `POST /api/users/bulk/update-squads` — `UsersBulkActionsController_bulkUpdateUsersInternalSquads`

## [Protected] Subscriptions

- `GET /api/subscriptions` — `SubscriptionsController_getAllSubscriptions`
- `GET /api/subscriptions/by-id/{userId}` — `SubscriptionsController_getSubscriptionByUuid`
- `GET /api/subscriptions/by-short-uuid/{shortUuid}` — `SubscriptionsController_getSubscriptionByShortUuidProtected`
- `GET /api/subscriptions/by-short-uuid/{shortUuid}/raw` — `SubscriptionsController_getRawSubscriptionByShortUuid`
- `GET /api/subscriptions/by-username/{username}` — `SubscriptionsController_getSubscriptionByUsername`
- `GET /api/subscriptions/connection-keys/{userId}` — `SubscriptionsController_getConnectionKeysByUserId`
- `GET /api/subscriptions/subpage-config/{shortUuid}` — `SubscriptionsController_getSubpageConfigByShortUuid`

## [Public] Subscription

- `GET /api/sub/{shortUuid}` — `SubscriptionController_getSubscription`
- `GET /api/sub/{shortUuid}/info` — `SubscriptionController_getSubscriptionInfoByShortUuid`
- `GET /api/sub/{shortUuid}/{clientType}` — `SubscriptionController_getSubscriptionByClientType`
