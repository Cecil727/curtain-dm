import { Check, ChevronDown, ChevronUp } from 'lucide-react'
import { Select } from 'radix-ui'

import { Button } from '@/components/ui/button'
import type { PresetGroup } from '@/stores/presets'

// Radix 不允许空字符串选项。预设 ID 必须以字母或数字开头。
const NO_PRESET = '_no-preset'
const ITEM_CLASS = 'relative flex min-h-7 cursor-default items-center rounded px-2 py-1 pr-7 outline-none data-highlighted:bg-accent data-highlighted:text-accent-foreground'

export function PresetSelect({ label, groups, value, disabled, onFocus, onValueChange }: {
  label: string
  groups: readonly PresetGroup[]
  value: string
  disabled: boolean
  onFocus: () => void
  onValueChange: (value: string) => void
}) {
  return (
    <Select.Root value={value || NO_PRESET} disabled={disabled}
      onValueChange={(next) => onValueChange(next === NO_PRESET ? '' : next)}>
      <Select.Trigger asChild>
        <Button type="button" aria-label={label} onFocus={onFocus}
          size="sm" variant="outline" className="min-w-24 max-w-48 flex-1 justify-between font-normal">
          <span className="min-w-0 truncate"><Select.Value placeholder="选择预设" /></span>
          <Select.Icon asChild><ChevronDown className="size-3.5 shrink-0" /></Select.Icon>
        </Button>
      </Select.Trigger>
      <Select.Portal>
        <Select.Content position="popper" align="start" sideOffset={4} collisionPadding={8}
          className="border-border bg-popover text-popover-foreground z-50 w-max min-w-(--radix-select-trigger-width) max-w-[min(20rem,var(--radix-select-content-available-width))] max-h-[min(18rem,var(--radix-select-content-available-height))] rounded-lg border text-sm shadow-lg">
          <Select.ScrollUpButton className="flex h-6 items-center justify-center">
            <ChevronUp className="size-4" />
          </Select.ScrollUpButton>
          <Select.Viewport className="min-h-0 p-1">
            <Select.Item value={NO_PRESET} className={ITEM_CLASS}>
              <Select.ItemText>选择预设</Select.ItemText>
            </Select.Item>
            {groups.filter((group) => group.characters.length > 0).map((group) => (
              <Select.Group key={group.id} className="border-border/60 mt-1 border-t pt-1">
                <Select.Label className="px-2 py-1 text-xs font-semibold">{group.title}</Select.Label>
                {group.characters.map((character) => (
                  <Select.Item key={character.id} value={character.id} className={ITEM_CLASS}>
                    <Select.ItemText className="wrap-anywhere">{character.name}</Select.ItemText>
                    <Select.ItemIndicator className="absolute right-2"><Check className="size-4" /></Select.ItemIndicator>
                  </Select.Item>
                ))}
              </Select.Group>
            ))}
          </Select.Viewport>
          <Select.ScrollDownButton className="flex h-6 items-center justify-center">
            <ChevronDown className="size-4" />
          </Select.ScrollDownButton>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  )
}
