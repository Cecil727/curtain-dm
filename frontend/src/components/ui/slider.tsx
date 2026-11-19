import * as React from "react"
import { Slider as SliderPrimitive } from "radix-ui"
import { cn } from "cn"

/**
 * 滑杆（shadcn/ui 的 radix-nova 风格手写版；原语来自 `radix-ui` 伞包里的 Slider）。
 *
 * 为什么手写而不是跑 shadcn CLI：仓库已依赖 `radix-ui@^1.6.7`（MIT），本组件零新增依赖，
 * 且与既有 `button.tsx` / `card.tsx` 的写法（`data-slot` + `cn` 合并 + 无 forwardRef）对齐。
 *
 * 受控用法（设置页的双滑杆）：
 *
 * ```tsx
 * <Slider min={256} max={16384} step={256} value={[v]} onValueChange={...} />
 * ```
 */
function Slider({
  className,
  defaultValue,
  value,
  min = 0,
  max = 100,
  thumbLabelledBy,
  ...props
}: React.ComponentProps<typeof SliderPrimitive.Root> & { thumbLabelledBy?: string }) {
  // 单值 / 多值滑杆都支持：按当前值数组渲染对应数量的 Thumb
  const values = React.useMemo<number[]>(
    () =>
      Array.isArray(value)
        ? value
        : Array.isArray(defaultValue)
          ? defaultValue
          : [min, max],
    [value, defaultValue, min, max]
  )

  return (
    <SliderPrimitive.Root
      data-slot="slider"
      defaultValue={defaultValue}
      value={value}
      min={min}
      max={max}
      className={cn(
        "relative flex w-full touch-none items-center select-none data-[disabled]:opacity-50 data-[orientation=vertical]:h-full data-[orientation=vertical]:min-h-44 data-[orientation=vertical]:w-auto data-[orientation=vertical]:flex-col",
        className
      )}
      {...props}
    >
      <SliderPrimitive.Track
        data-slot="slider-track"
        className="bg-muted relative h-1.5 w-full grow overflow-hidden rounded-full data-[orientation=vertical]:h-full data-[orientation=vertical]:w-1.5"
      >
        <SliderPrimitive.Range
          data-slot="slider-range"
          className="bg-primary absolute h-full data-[orientation=vertical]:w-full"
        />
      </SliderPrimitive.Track>
      {Array.from({ length: values.length }, (_unused, index) => (
        <SliderPrimitive.Thumb
          data-slot="slider-thumb"
          key={index}
          aria-labelledby={thumbLabelledBy}
          className="border-primary bg-background block size-4 shrink-0 rounded-full border shadow-sm transition-control outline-none hover:ring-4 focus-visible:ring-4 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50"
        />
      ))}
    </SliderPrimitive.Root>
  )
}

export { Slider }
