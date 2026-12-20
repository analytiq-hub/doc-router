"use client";

import { toastActionError } from '@/utils/toastActionError';
import React, { useState, useEffect, useMemo } from 'react';
import { DocRouterTeamApi } from '@/utils/api';
import { useRouter } from '@/utils/appRouter';
import { toast } from 'sonner';
import InfoTooltip from '@/components/InfoTooltip';
import { useTeamAllTags } from '@/api/teamQueries';
import { TagCheckboxList } from '@/components/TagCheckboxList';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldContent, FieldDescription, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';

const CaseCreate: React.FC<{ teamId: string; caseId?: string }> = ({
  teamId,
  caseId: editCaseId,
}) => {
  const docRouterTeamApi = useMemo(() => new DocRouterTeamApi(teamId), [teamId]);
  const router = useRouter();
  const [isLoading, setIsLoading] = useState(false);
  const { data: availableTags = [] } = useTeamAllTags(teamId);
  const [displayName, setDisplayName] = useState('');
  const [caseIdReadonly, setCaseIdReadonly] = useState('');
  const [selectedTagIds, setSelectedTagIds] = useState<string[]>([]);
  const [metadataFields, setMetadataFields] = useState<Array<{ id: string; key: string; value: string }>>([]);

  useEffect(() => {
    async function load() {
      if (!editCaseId) return;
      setIsLoading(true);
      try {
        const c = await docRouterTeamApi.getCase({ caseId: decodeURIComponent(editCaseId) });
        setCaseIdReadonly(c.case_id);
        setDisplayName(c.name);
        setSelectedTagIds(c.tag_ids || []);
        setMetadataFields(
          Object.entries(c.metadata || {}).map(([key, value], index) => ({
            id: `field_${index}`,
            key,
            value,
          }))
        );
      } catch (error) {
        toastActionError('Failed to load case', error);
      } finally {
        setIsLoading(false);
      }
    }
    void load();
  }, [editCaseId, docRouterTeamApi]);

  const metadataObject = () => {
    const out: Record<string, string> = {};
    for (const field of metadataFields) {
      const k = field.key.trim();
      const v = field.value.trim();
      if (k && v) out[k] = v;
    }
    return out;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsLoading(true);
    try {
      const metadata = metadataObject();
      if (editCaseId) {
        await docRouterTeamApi.updateCase({
          caseId: decodeURIComponent(editCaseId),
          body: {
            name: displayName.trim() || undefined,
            tag_ids: selectedTagIds,
            metadata,
          },
        });
        router.push(`/teams/${teamId}/cases/${encodeURIComponent(decodeURIComponent(editCaseId))}`);
      } else {
        const name = displayName.trim();
        if (!name) {
          toast.error('Case name is required');
          setIsLoading(false);
          return;
        }
        const created = await docRouterTeamApi.createCase({
          body: {
            name,
            tag_ids: selectedTagIds,
            metadata,
          },
        });
        router.push(`/teams/${teamId}/cases/${encodeURIComponent(created.case_id)}`);
      }
    } catch (error) {
      toastActionError('Failed to save case', error);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Card className="max-w-3xl">
      <CardHeader className="flex flex-row items-center gap-2 space-y-0">
        <CardTitle>{editCaseId ? 'Update case' : 'Create case'}</CardTitle>
        <InfoTooltip
          title="About cases"
          content={
            <p>
              Cases group documents under a server-assigned id with a name you choose (names may
              repeat). Assign documents on upload or from the document list.
            </p>
          }
        />
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="space-y-6">
          {editCaseId ? (
            <Field>
              <FieldLabel htmlFor="case-id">Case ID</FieldLabel>
              <FieldContent>
                <Input id="case-id" value={caseIdReadonly} disabled className="font-mono text-xs" />
              </FieldContent>
              <FieldDescription>Server-assigned; used in URLs and document assignment.</FieldDescription>
            </Field>
          ) : null}
          <Field>
            <FieldLabel htmlFor="case-name">Case name</FieldLabel>
            <FieldContent>
              <Input
                id="case-name"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                disabled={isLoading}
                placeholder="e.g. Smith — auto loss"
                required
              />
            </FieldContent>
          </Field>
          <Field>
            <FieldLabel>Tags</FieldLabel>
            <FieldContent>
              <TagCheckboxList
                tags={availableTags}
                selectedIds={selectedTagIds}
                onChange={setSelectedTagIds}
                disabled={isLoading}
              />
            </FieldContent>
          </Field>
          <Field>
            <div className="flex items-center justify-between">
              <FieldLabel>Metadata</FieldLabel>
              <Button
                type="button"
                variant="link"
                size="sm"
                className="h-auto px-0"
                onClick={() =>
                  setMetadataFields((prev) => [...prev, { id: `field_${Date.now()}`, key: '', value: '' }])
                }
              >
                Add field
              </Button>
            </div>
            <FieldContent className="space-y-2">
              {metadataFields.map((field) => (
                <div key={field.id} className="flex gap-2">
                  <Input
                    className="flex-1"
                    placeholder="Key"
                    value={field.key}
                    onChange={(e) =>
                      setMetadataFields((prev) =>
                        prev.map((f) => (f.id === field.id ? { ...f, key: e.target.value } : f))
                      )
                    }
                    disabled={isLoading}
                  />
                  <Input
                    className="flex-1"
                    placeholder="Value"
                    value={field.value}
                    onChange={(e) =>
                      setMetadataFields((prev) =>
                        prev.map((f) => (f.id === field.id ? { ...f, value: e.target.value } : f))
                      )
                    }
                    disabled={isLoading}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="text-destructive shrink-0"
                    onClick={() => setMetadataFields((prev) => prev.filter((f) => f.id !== field.id))}
                  >
                    Remove
                  </Button>
                </div>
              ))}
              {!metadataFields.length ? (
                <FieldDescription>No metadata fields yet.</FieldDescription>
              ) : null}
            </FieldContent>
          </Field>
          <Button type="submit" disabled={isLoading}>
            {editCaseId ? 'Save changes' : 'Create case'}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
};

export default CaseCreate;
