import { useMemo } from 'react';
import type { ModelProvider } from '@/api/admin';
import {
    ModelPicker,
    type PickerGroup as ListGroup,
} from '@/components/model-picker/ModelPicker';
import { PAID_FROM, PROVIDER_NAME, type PickedModel, type PickerGroup } from '../upstreamModels';

/**
 * The model picker as the console uses it: grouped by provider, ids first.
 *
 * With more than one group, the group *is* the provider: choosing a Claude
 * model on an OpenCode row is how the row moves to Claude. Any id can be
 * typed, because provider lists lag releases; a model OpenCode has refused
 * over chat is shown but can't be picked.
 */
export function UpstreamPicker({
    id,
    labelId,
    groups,
    value,
    onChange,
    none,
    placeholder,
}: {
    id: string;
    labelId: string;
    groups: PickerGroup[];
    value: PickedModel | null;
    onChange: (next: PickedModel | null) => void;
    none?: { label: string; detail?: string };
    placeholder?: string;
}) {
    const listGroups = useMemo<ListGroup[]>(
        () =>
            groups.map((group) => ({
                key: group.provider,
                title: PROVIDER_NAME[group.provider],
                note: PAID_FROM[group.provider],
                loading: group.loading,
                error: group.error,
                allowCustom: true,
                monoCustom: true,
                options: group.models.map((model) => ({
                    value: model.id,
                    primary: model.id,
                    mono: true,
                    secondary: model.name,
                    badge: model.deprecated ? 'Retiring' : null,
                    badgeTone: 'caution' as const,
                    disabled: model.unsupported ? 'Doesn’t work over chat yet' : null,
                })),
            })),
        [groups],
    );

    return (
        <ModelPicker
            id={id}
            labelId={labelId}
            groups={listGroups}
            value={value ? { group: value.provider, value: value.id } : null}
            onChange={(next) =>
                onChange(next ? { provider: next.group as ModelProvider, id: next.value } : null)
            }
            none={none}
            placeholder={placeholder}
        />
    );
}
