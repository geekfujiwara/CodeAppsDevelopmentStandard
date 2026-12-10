targetScope = 'resourceGroup'

param webClientId string
param apiClientId string
param resourcePrefix string
param primaryAdminUpn string
param allowedTenantDomainMap string
param diagnosticWorkspaceId string = ''
param blobDataOwnerRoleId string
param blobDataContributorRoleId string
param queueDataContributorRoleId string
param signalRAppServerRoleId string
param location string = resourceGroup().location
@minValue(1)
@maxValue(365)
param retentionDays int = 90
@minValue(0)
@maxValue(12)
param alwaysReadyInstanceCount int = 0
@minValue(1)
@maxValue(40)
param maximumInstanceCount int = 40
@minValue(1)
@maxValue(128)
param perInstanceConcurrency int = 32

var suffix = uniqueString(subscription().id, resourceGroup().id)
var compactPrefix = take(replace(toLower(resourcePrefix), '-', ''), 11)
var appName = '${resourcePrefix}-${suffix}'
var storageName = take('${compactPrefix}data${suffix}', 24)
var hostStorageName = take('${compactPrefix}host${suffix}', 24)
var containerName = 'quiz'
var packageContainerName = 'deployment-packages'
var aggregateQueueName = 'answer-events'
var integrationSubnet = 'app-integration'
var endpointSubnet = 'blob-endpoint'
var appTags = { workload: '${APP_DISPLAY_NAME}', deploymentKit: 'live-quiz' }
var frontDoorName = '${resourcePrefix}-${suffix}'
var signalRName = '${resourcePrefix}-${suffix}'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${resourcePrefix}'
  location: location
  tags: appTags
  properties: {
    addressSpace: { addressPrefixes: ['10.83.0.0/24'] }
    subnets: [
      {
        name: integrationSubnet
        properties: {
          addressPrefix: '10.83.0.0/26'
          delegations: [
            {
              name: 'functions-flex'
              properties: { serviceName: 'Microsoft.App/environments' }
            }
          ]
        }
      }
      {
        name: endpointSubnet
        properties: {
          addressPrefix: '10.83.0.64/27'
          privateEndpointNetworkPolicies: 'Disabled'
        }
      }
    ]
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  tags: appTags
  properties: {
    supportsHttpsTrafficOnly: true
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Disabled'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'None'
    }
  }
  resource blobs 'blobServices' = {
    name: 'default'
    resource container 'containers' = {
      name: containerName
      properties: { publicAccess: 'None' }
    }
  }
  resource queues 'queueServices' = {
    name: 'default'
    resource aggregate 'queues' = {
      name: aggregateQueueName
    }
  }
  resource retention 'managementPolicies' = {
    name: 'default'
    properties: {
      policy: {
        rules: [
          {
            name: 'delete-run-data'
            enabled: true
            type: 'Lifecycle'
            definition: {
              filters: { blobTypes: ['blockBlob'], prefixMatch: ['${containerName}/runs/'] }
              actions: { baseBlob: { delete: { daysAfterCreationGreaterThan: retentionDays } } }
            }
          }
        ]
      }
    }
  }
}

resource dns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: 'privatelink.blob.${environment().suffixes.storage}'
  location: 'global'
}

resource queueDns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: 'privatelink.queue.${environment().suffixes.storage}'
  location: 'global'
}

resource signalrDns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: 'privatelink.service.signalr.net'
  location: 'global'
}

resource dnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: dns
  name: '${resourcePrefix}-vnet'
  location: 'global'
  properties: {
    virtualNetwork: { id: vnet.id }
    registrationEnabled: false
  }
}

resource queueDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: queueDns
  name: '${resourcePrefix}-vnet'
  location: 'global'
  properties: {
    virtualNetwork: { id: vnet.id }
    registrationEnabled: false
  }
}

resource signalrDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: signalrDns
  name: '${resourcePrefix}-vnet'
  location: 'global'
  properties: {
    virtualNetwork: { id: vnet.id }
    registrationEnabled: false
  }
}

resource privateBlob 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-${resourcePrefix}-blob'
  location: location
  tags: appTags
  properties: {
    subnet: { id: '${vnet.id}/subnets/${endpointSubnet}' }
    privateLinkServiceConnections: [
      {
        name: 'blob'
        properties: { privateLinkServiceId: storage.id, groupIds: ['blob'] }
      }
    ]
  }
  resource zoneGroup 'privateDnsZoneGroups' = {
    name: 'blob'
    properties: {
      privateDnsZoneConfigs: [
        { name: 'blob', properties: { privateDnsZoneId: dns.id } }
      ]
    }
  }
}

resource privateQueue 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-${resourcePrefix}-queue'
  location: location
  tags: appTags
  properties: {
    subnet: { id: '${vnet.id}/subnets/${endpointSubnet}' }
    privateLinkServiceConnections: [
      {
        name: 'queue'
        properties: { privateLinkServiceId: storage.id, groupIds: ['queue'] }
      }
    ]
  }
  resource zoneGroup 'privateDnsZoneGroups' = {
    name: 'queue'
    properties: {
      privateDnsZoneConfigs: [
        { name: 'queue', properties: { privateDnsZoneId: queueDns.id } }
      ]
    }
  }
}

resource runtimeIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${resourcePrefix}'
  location: location
  tags: appTags
}

resource realtime 'Microsoft.SignalRService/SignalR@2024-03-01' = {
  name: signalRName
  location: location
  tags: appTags
  sku: { name: 'Premium_P1', tier: 'Premium', capacity: 1 }
  properties: {
    features: [{ flag: 'ServiceMode', value: 'Serverless' }]
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: true
    disableAadAuth: false
    cors: {
      allowedOrigins: [
        'https://${frontDoor::endpoint.properties.hostName}'
        'https://${appName}.azurewebsites.net'
      ]
    }
  }

}

resource signalrDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(diagnosticWorkspaceId)) {
  name: '${resourcePrefix}-governance'
  scope: realtime
  properties: {
    workspaceId: diagnosticWorkspaceId
    logs: [{ category: 'AllLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource signalrEndpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-${resourcePrefix}-signalr'
  location: location
  tags: appTags
  properties: {
    subnet: { id: '${vnet.id}/subnets/${endpointSubnet}' }
    privateLinkServiceConnections: [
      {
        name: 'signalr'
        properties: { privateLinkServiceId: realtime.id, groupIds: ['signalr'] }
      }
    ]
  }
  resource zoneGroup 'privateDnsZoneGroups' = {
    name: 'signalr'
    properties: {
      privateDnsZoneConfigs: [
        { name: 'signalr', properties: { privateDnsZoneId: signalrDns.id } }
      ]
    }
  }
}

resource hostStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: hostStorageName
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  tags: appTags
  properties: {
    supportsHttpsTrafficOnly: true
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Disabled'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    networkAcls: { defaultAction: 'Deny', bypass: 'None' }
  }
  resource blobs 'blobServices' = {
    name: 'default'
    resource packages 'containers' = {
      name: packageContainerName
      properties: { publicAccess: 'None' }
    }
  }
}

resource hostBlob 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-${resourcePrefix}-host'
  location: location
  tags: appTags
  properties: {
    subnet: { id: '${vnet.id}/subnets/${endpointSubnet}' }
    privateLinkServiceConnections: [
      { name: 'host-blob', properties: { privateLinkServiceId: hostStorage.id, groupIds: ['blob'] } }
    ]
  }
  resource zoneGroup 'privateDnsZoneGroups' = {
    name: 'blob'
    properties: {
      privateDnsZoneConfigs: [
        { name: 'host-blob', properties: { privateDnsZoneId: dns.id } }
      ]
    }
  }
}

resource hostRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: hostStorage
  name: guid(hostStorage.id, runtimeIdentity.id, 'functions-host')
  properties: {
    principalId: runtimeIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataOwnerRoleId)
  }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'plan-${resourcePrefix}'
  location: location
  kind: 'functionapp'
  tags: appTags
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}

resource app 'Microsoft.Web/sites@2024-04-01' = {
  name: appName
  location: location
  kind: 'functionapp,linux'
  tags: appTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${runtimeIdentity.id}': {} }
  }
  properties: {
    serverFarmId: plan.id
    virtualNetworkSubnetId: '${vnet.id}/subnets/${integrationSubnet}'
    httpsOnly: true
    publicNetworkAccess: 'Enabled'
    clientAffinityEnabled: false
    siteConfig: {
      http20Enabled: true
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      ftpsState: 'Disabled'
    }
    functionAppConfig: {
      runtime: { name: 'node', version: '24' }
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${hostStorage.properties.primaryEndpoints.blob}${hostStorage::blobs::packages.name}'
          authentication: {
            type: 'UserAssignedIdentity'
            userAssignedIdentityResourceId: runtimeIdentity.id
          }
        }
      }
      scaleAndConcurrency: {
        instanceMemoryMB: 2048
        maximumInstanceCount: maximumInstanceCount
        triggers: { http: { perInstanceConcurrency: perInstanceConcurrency } }
        alwaysReady: [{ name: 'http', instanceCount: alwaysReadyInstanceCount }]
      }
    }
  }
  dependsOn: [
    dnsLink
    queueDnsLink
    signalrDnsLink
    hostBlob::zoneGroup
    privateBlob::zoneGroup
    privateQueue::zoneGroup
    signalrEndpoint::zoneGroup
    hostRole
    dataRole
    queueRole
    signalrRole
  ]
  resource settings 'config' = {
    name: 'appsettings'
    properties: {
      NODE_ENV: 'production'
      ENTRA_WEB_CLIENT_ID: webClientId
      ENTRA_API_CLIENT_ID: apiClientId
      PRIMARY_ADMIN_UPN: primaryAdminUpn
      ACCESS_TENANT_DOMAIN_MAP: allowedTenantDomainMap
      PUBLIC_ORIGIN: 'https://${frontDoor::endpoint.properties.hostName}'
      DIRECT_ORIGIN: 'https://${appName}.azurewebsites.net'
      BLOB_ENDPOINT: storage.properties.primaryEndpoints.blob
      BLOB_CONTAINER: containerName
      QUEUE_ENDPOINT: storage.properties.primaryEndpoints.queue
      AGGREGATE_QUEUE: aggregateQueueName
      AzureSignalRConnectionString__serviceUri: 'https://${realtime.properties.hostName}'
      AzureSignalRConnectionString__credential: 'managedidentity'
      AzureSignalRConnectionString__clientId: runtimeIdentity.properties.clientId
      QuizStorage__queueServiceUri: storage.properties.primaryEndpoints.queue
      QuizStorage__credential: 'managedidentity'
      QuizStorage__clientId: runtimeIdentity.properties.clientId
      AZURE_CLIENT_ID: runtimeIdentity.properties.clientId
      AzureWebJobsStorage__blobServiceUri: hostStorage.properties.primaryEndpoints.blob
      AzureWebJobsStorage__credential: 'managedidentity'
      AzureWebJobsStorage__clientId: runtimeIdentity.properties.clientId
      FUNCTIONS_NODE_BLOCK_ON_ENTRY_POINT_ERROR: 'true'
    }
  }
  resource scmPolicy 'basicPublishingCredentialsPolicies' = {
    name: 'scm'
    properties: { allow: false }
  }
  resource ftpPolicy 'basicPublishingCredentialsPolicies' = {
    name: 'ftp'
    properties: { allow: false }
  }
}

resource frontDoor 'Microsoft.Cdn/profiles@2024-02-01' = {
  name: frontDoorName
  location: 'global'
  tags: appTags
  sku: { name: 'Premium_AzureFrontDoor' }
  properties: { originResponseTimeoutSeconds: 30 }

  resource endpoint 'afdEndpoints' = {
    name: frontDoorName
    location: 'global'
    tags: appTags
    properties: { enabledState: 'Enabled' }

    resource route 'routes' = {
      name: '${resourcePrefix}-all'
      properties: {
        enabledState: 'Enabled'
        forwardingProtocol: 'HttpsOnly'
        httpsRedirect: 'Enabled'
        linkToDefaultDomain: 'Enabled'
        originGroup: { id: originGroup.id }
        originPath: '/'
        patternsToMatch: ['/*']
        supportedProtocols: ['Http', 'Https']
      }
      dependsOn: [originGroup::origin]
    }
  }

  resource originGroup 'originGroups' = {
    name: '${resourcePrefix}-app'
    properties: {
      loadBalancingSettings: {
        sampleSize: 4
        successfulSamplesRequired: 3
        additionalLatencyInMilliseconds: 0
      }
      healthProbeSettings: {
        probePath: '/healthz'
        probeRequestType: 'GET'
        probeProtocol: 'Https'
        probeIntervalInSeconds: 30
      }
      sessionAffinityState: 'Disabled'
    }
    resource origin 'origins' = {
      name: '${resourcePrefix}-functions'
      properties: {
        hostName: app.properties.defaultHostName
        originHostHeader: app.properties.defaultHostName
        httpPort: 80
        httpsPort: 443
        priority: 1
        weight: 1000
        enabledState: 'Enabled'
        enforceCertificateNameCheck: true
        sharedPrivateLinkResource: {
          groupId: 'sites'
          privateLink: { id: app.id }
          privateLinkLocation: location
          requestMessage: '${APP_DISPLAY_NAME} Front Door origin'
        }
      }
    }
  }

  resource security 'securityPolicies' = {
    name: '${resourcePrefix}-waf'
    properties: {
      parameters: {
        type: 'WebApplicationFirewall'
        wafPolicy: { id: waf.id }
        associations: [
          {
            domains: [{ id: endpoint.id }]
            patternsToMatch: ['/*']
          }
        ]
      }
    }
    dependsOn: [endpoint::route]
  }
}

resource frontDoorDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(diagnosticWorkspaceId)) {
  name: '${resourcePrefix}-governance'
  scope: frontDoor
  properties: {
    workspaceId: diagnosticWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource waf 'Microsoft.Network/FrontDoorWebApplicationFirewallPolicies@2024-02-01' = {
  name: '${compactPrefix}${suffix}waf'
  location: 'global'
  tags: appTags
  sku: { name: 'Premium_AzureFrontDoor' }
  properties: {
    policySettings: {
      enabledState: 'Enabled'
      mode: 'Prevention'
    }
    managedRules: {
      managedRuleSets: [
        {
          ruleSetType: 'Microsoft_DefaultRuleSet'
          ruleSetVersion: '2.1'
          ruleSetAction: 'Block'
          ruleGroupOverrides: []
          exclusions: []
        }
        {
          ruleSetType: 'Microsoft_BotManagerRuleSet'
          ruleSetVersion: '1.0'
          ruleSetAction: 'Block'
        }
      ]
    }
  }

}

resource dataRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage::blobs::container
  name: guid(storage::blobs::container.id, runtimeIdentity.id, 'quiz-blob-write')
  properties: {
    principalId: runtimeIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributorRoleId)
  }
}

resource queueRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage::queues::aggregate
  name: guid(storage::queues::aggregate.id, runtimeIdentity.id, 'quiz-queue')
  properties: {
    principalId: runtimeIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', queueDataContributorRoleId)
  }
}

resource signalrRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: realtime
  name: guid(realtime.id, runtimeIdentity.id, 'functions-realtime')
  properties: {
    principalId: runtimeIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', signalRAppServerRoleId)
  }
}

output functionName string = app.name
output functionOrigin string = 'https://${app.properties.defaultHostName}'
output origin string = 'https://${frontDoor::endpoint.properties.hostName}'
output storageAccount string = storage.name
output hostStorageAccount string = hostStorage.name
output signalRName string = realtime.name
output frontDoorName string = frontDoor.name
