'use client';

import React, { useState, useEffect, useMemo } from 'react';
import { DataTable, type DataTableColumn } from '@/components/data-table';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { DocRouterAccountApi } from '@/utils/api';
import { LLMProvider } from '@docrouter/sdk';
import { LLMChatModel, LLMEmbeddingModel } from '@docrouter/sdk';
import LLMTestModal from './LLMTestModal';
import LLMEmbeddingTestModal from './LLMEmbeddingTestModal';
import { useLlmMaxConcurrentSettings } from './useLlmMaxConcurrentSettings';
import { perMillion } from '@/lib/llmCost';

const LLMModelsConfig: React.FC = () => {
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), []);
  const { loadMaxConcurrentSettings, createMaxConcurrentColumn } =
    useLlmMaxConcurrentSettings(docRouterAccountApi);
  const [providers, setProviders] = useState<LLMProvider[]>([]);
  const [chatModels, setChatModels] = useState<LLMChatModel[]>([]);
  const [embeddingModels, setEmbeddingModels] = useState<LLMEmbeddingModel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  
  // Test modal state
  const [testModalOpen, setTestModalOpen] = useState(false);
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [embeddingTestModalOpen, setEmbeddingTestModalOpen] = useState(false);
  const [selectedEmbeddingModel, setSelectedEmbeddingModel] = useState<string>('');

  useEffect(() => {
    const fetchData = async () => {
      try {
        setLoading(true);
        const [providersResponse, modelsResponse] = await Promise.all([
          docRouterAccountApi.listLLMProviders(),
          docRouterAccountApi.listLLMModels({}),
          loadMaxConcurrentSettings(),
        ]);
        setProviders(providersResponse.providers);
        setChatModels(modelsResponse.chat_models);
        setEmbeddingModels(modelsResponse.embedding_models);
      } catch (error) {
        console.error('Error fetching data:', error);
        setError('An error occurred while fetching data.');
      } finally {
        setLoading(false);
      }
    };

    fetchData();
  }, [docRouterAccountApi, loadMaxConcurrentSettings]);

  type ModelRow = {
    id: string
    provider: string
    name: string
    enabled: boolean
    max_input_tokens: number
    max_output_tokens?: number
    dimensions?: number
    input_cost_per_token: number
    output_cost_per_token?: number
    input_cost_per_token_batches?: number
  }

  const maxConcurrentColumn = createMaxConcurrentColumn<ModelRow>({
    getModelName: (row) => String(row.name),
    isEnabled: (row) => Boolean(row.enabled),
  });

  const handleToggleModel = async (providerName: string, model: string, enabled: boolean) => {
    const provider = providers.find(p => p.name === providerName);
    if (!provider) return;

    try {
      const updatedModels = enabled
        ? [...provider.litellm_models_enabled, model]
        : provider.litellm_models_enabled.filter(m => m !== model);
      const chatAgent = provider.litellm_models_chat_agent ?? [];
      const updatedChatAgent = chatAgent.filter(m => updatedModels.includes(m));

      await docRouterAccountApi.setLLMProviderConfig(providerName, {
        enabled: provider.enabled,
        token: null,
        litellm_models_enabled: updatedModels,
        litellm_models_chat_agent: updatedChatAgent
      });

      // Refresh providers data
      const response = await docRouterAccountApi.listLLMProviders();
      setProviders(response.providers);
    } catch (error) {
      console.error('Error toggling model:', error);
      setError('An error occurred while updating the model.');
    }
  };

  const handleTestModel = (modelName: string) => {
    setSelectedModel(modelName);
    setTestModalOpen(true);
  };

  const handleCloseTestModal = () => {
    setTestModalOpen(false);
    setSelectedModel('');
  };

  const handleTestEmbeddingModel = (modelName: string) => {
    setSelectedEmbeddingModel(modelName);
    setEmbeddingTestModalOpen(true);
  };

  const handleCloseEmbeddingTestModal = () => {
    setEmbeddingTestModalOpen(false);
    setSelectedEmbeddingModel('');
  };

  // Chat models columns (with test button)
  const chatModelColumns: DataTableColumn<ModelRow>[] = [
    { field: 'provider', headerName: 'Provider', flex: 1, minWidth: 120 },
    { field: 'name', headerName: 'Model Name', flex: 1, minWidth: 150 },
    {
      field: 'enabled',
      headerName: 'Enabled',
      width: 100,
      minWidth: 100,
      sortable: false,
      renderCell: ({ row }) => (
        <Switch
          checked={row.enabled}
          onCheckedChange={(checked) => void handleToggleModel(row.provider, row.name, checked === true)}
        />
      ),
    },
    {
      field: 'test',
      headerName: 'Test',
      width: 100,
      minWidth: 100,
      sortable: false,
      renderCell: ({ row }) => (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => handleTestModel(row.name)}
          disabled={!row.enabled}
        >
          Test
        </Button>
      ),
    },
    maxConcurrentColumn,
    { field: 'max_input_tokens', headerName: 'Max Input Tokens', width: 140, minWidth: 140 },
    { field: 'max_output_tokens', headerName: 'Max Output Tokens', width: 140, minWidth: 140 },
    { field: 'input_cost_per_token', headerName: 'Input $/1M tokens', width: 140, minWidth: 140, valueFormatter: (v: number) => perMillion(v) },
    { field: 'output_cost_per_token', headerName: 'Output $/1M tokens', width: 150, minWidth: 150, valueFormatter: (v: number) => perMillion(v) },
  ];

  // Embedding models columns (with test button)
  const embeddingModelColumns: DataTableColumn<ModelRow>[] = [
    { field: 'provider', headerName: 'Provider', flex: 1, minWidth: 120 },
    { field: 'name', headerName: 'Model Name', flex: 1, minWidth: 150 },
    {
      field: 'enabled',
      headerName: 'Enabled',
      width: 100,
      minWidth: 100,
      sortable: false,
      renderCell: ({ row }) => (
        <Switch
          checked={row.enabled}
          onCheckedChange={(checked) => void handleToggleModel(row.provider, row.name, checked === true)}
        />
      ),
    },
    {
      field: 'test',
      headerName: 'Test',
      width: 100,
      minWidth: 100,
      sortable: false,
      renderCell: ({ row }) => (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => handleTestEmbeddingModel(row.name)}
          disabled={!row.enabled}
        >
          Test
        </Button>
      ),
    },
    maxConcurrentColumn,
    { field: 'max_input_tokens', headerName: 'Max Input Tokens', width: 140, minWidth: 140 },
    { field: 'dimensions', headerName: 'Dimensions', width: 120, minWidth: 120 },
    { field: 'input_cost_per_token', headerName: 'Input $/1M tokens', width: 140, minWidth: 140, valueFormatter: (v: number) => perMillion(v) },
    { field: 'input_cost_per_token_batches', headerName: 'Batch input $/1M tokens', width: 180, minWidth: 180, valueFormatter: (v: number) => perMillion(v) },
  ];

  if (loading) return <div>Loading...</div>;
  if (error) return <div className="text-red-500">{error}</div>;

  // Build chat model rows
  const chatModelRows = providers.flatMap(provider =>
    provider.litellm_models_available
      .filter(modelName => {
        const chatModelInfo = chatModels.find(m => 
          m.litellm_model === modelName && 
          m.litellm_provider === provider.litellm_provider
        );
        return chatModelInfo !== undefined;
      })
      .map(modelName => {
        const chatModelInfo = chatModels.find(m => 
          m.litellm_model === modelName && 
          m.litellm_provider === provider.litellm_provider
        );
        
        return {
          id: `${provider.name}-${modelName}`,
          provider: provider.name,
          name: modelName,
          enabled: provider.litellm_models_enabled.includes(modelName),
          max_input_tokens: chatModelInfo?.max_input_tokens ?? 0,
          max_output_tokens: chatModelInfo?.max_output_tokens ?? 0,
          input_cost_per_token: chatModelInfo?.input_cost_per_token ?? 0,
          output_cost_per_token: chatModelInfo?.output_cost_per_token ?? 0,
        };
      })
  );

  // Build embedding model rows
  const embeddingModelRows = providers.flatMap(provider =>
    provider.litellm_models_available
      .filter(modelName => {
        const embeddingModelInfo = embeddingModels.find(m => 
          m.litellm_model === modelName && 
          m.litellm_provider === provider.litellm_provider
        );
        return embeddingModelInfo !== undefined;
      })
      .map(modelName => {
        const embeddingModelInfo = embeddingModels.find(m => 
          m.litellm_model === modelName && 
          m.litellm_provider === provider.litellm_provider
        );
        
        // Type-safe access to embedding model properties
        const inputCostPerToken = embeddingModelInfo?.input_cost_per_token ?? 0;
        const inputCostPerTokenBatches = embeddingModelInfo 
          ? ('input_cost_per_token_batches' in embeddingModelInfo 
              ? embeddingModelInfo.input_cost_per_token_batches 
              : 0)
          : 0;
        
        return {
          id: `${provider.name}-${modelName}`,
          provider: provider.name,
          name: modelName,
          enabled: provider.litellm_models_enabled.includes(modelName),
          max_input_tokens: embeddingModelInfo?.max_input_tokens ?? 0,
          dimensions: embeddingModelInfo?.dimensions ?? 0,
          input_cost_per_token: inputCostPerToken,
          input_cost_per_token_batches: inputCostPerTokenBatches,
        };
      })
  );

  return (
    <div className="bg-white p-6 rounded-lg shadow">
      <h2 className="text-lg font-semibold text-gray-900 mb-2">LLM Models Configuration</h2>
      <p className="text-sm text-gray-600 mb-6">
        Max concurrent limits are per worker process. Leave empty or set to 0 for unlimited (default).
      </p>
      
      {/* Chat Models Section */}
      <div className="mb-8">
        <h3 className="text-lg font-semibold text-gray-900 mb-4">Chat Models</h3>
        <div className="w-full overflow-x-auto">
          <DataTable rows={chatModelRows} columns={chatModelColumns} getRowId={(row) => row.id} />
        </div>
      </div>

      {/* Embedding Models Section */}
      <div>
        <h3 className="text-lg font-semibold text-gray-900 mb-4">Embedding Models</h3>
        <div className="w-full overflow-x-auto">
          <DataTable rows={embeddingModelRows} columns={embeddingModelColumns} getRowId={(row) => row.id} />
        </div>
      </div>

      {/* Test Modals */}
      <LLMTestModal
        open={testModalOpen}
        onClose={handleCloseTestModal}
        modelName={selectedModel}
      />
      <LLMEmbeddingTestModal
        open={embeddingTestModalOpen}
        onClose={handleCloseEmbeddingTestModal}
        modelName={selectedEmbeddingModel}
      />
    </div>
  );
};

export default LLMModelsConfig;
