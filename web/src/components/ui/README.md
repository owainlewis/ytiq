# UI Primitives

## Overview

Low-level UI building blocks for the web app. These are shadcn/ui components
(style `radix-nova`, set in `web/components.json`). Most wrap a Radix primitive
from the `radix-ui` package and add Tailwind classes. They hold no app data and
make no API calls. App components in `../` compose them.

## Interface

Each file exports named components. There are no default exports. Import with
the `@/components/ui/<file>` alias.

| File | Exports |
| --- | --- |
| `alert-dialog.tsx` | `AlertDialog`, `AlertDialogAction`, `AlertDialogCancel`, `AlertDialogContent`, `AlertDialogDescription`, `AlertDialogFooter`, `AlertDialogHeader`, `AlertDialogMedia`, `AlertDialogOverlay`, `AlertDialogPortal`, `AlertDialogTitle`, `AlertDialogTrigger` |
| `avatar.tsx` | `Avatar`, `AvatarImage`, `AvatarFallback`, `AvatarGroup`, `AvatarGroupCount`, `AvatarBadge` |
| `badge.tsx` | `Badge`, `badgeVariants` |
| `button.tsx` | `Button`, `buttonVariants` |
| `card.tsx` | `Card`, `CardHeader`, `CardFooter`, `CardTitle`, `CardAction`, `CardDescription`, `CardContent` |
| `checkbox.tsx` | `Checkbox` |
| `command.tsx` | `Command`, `CommandDialog`, `CommandInput`, `CommandList`, `CommandEmpty`, `CommandGroup`, `CommandItem`, `CommandShortcut`, `CommandSeparator` |
| `dialog.tsx` | `Dialog`, `DialogClose`, `DialogContent`, `DialogDescription`, `DialogFooter`, `DialogHeader`, `DialogOverlay`, `DialogPortal`, `DialogTitle`, `DialogTrigger` |
| `dropdown-menu.tsx` | `DropdownMenu`, `DropdownMenuPortal`, `DropdownMenuTrigger`, `DropdownMenuContent`, `DropdownMenuGroup`, `DropdownMenuLabel`, `DropdownMenuItem`, `DropdownMenuCheckboxItem`, `DropdownMenuRadioGroup`, `DropdownMenuRadioItem`, `DropdownMenuSeparator`, `DropdownMenuShortcut`, `DropdownMenuSub`, `DropdownMenuSubTrigger`, `DropdownMenuSubContent` |
| `input-group.tsx` | `InputGroup`, `InputGroupAddon`, `InputGroupButton`, `InputGroupText`, `InputGroupInput`, `InputGroupTextarea` |
| `input.tsx` | `Input` |
| `label.tsx` | `Label` |
| `popover.tsx` | `Popover`, `PopoverAnchor`, `PopoverContent`, `PopoverDescription`, `PopoverHeader`, `PopoverTitle`, `PopoverTrigger` |
| `scroll-area.tsx` | `ScrollArea`, `ScrollBar` |
| `select.tsx` | `Select`, `SelectContent`, `SelectGroup`, `SelectItem`, `SelectLabel`, `SelectScrollDownButton`, `SelectScrollUpButton`, `SelectSeparator`, `SelectTrigger`, `SelectValue` |
| `separator.tsx` | `Separator` |
| `sheet.tsx` | `Sheet`, `SheetTrigger`, `SheetClose`, `SheetContent`, `SheetHeader`, `SheetFooter`, `SheetTitle`, `SheetDescription` |
| `sidebar.tsx` | `Sidebar`, `SidebarContent`, `SidebarFooter`, `SidebarGroup`, `SidebarGroupAction`, `SidebarGroupContent`, `SidebarGroupLabel`, `SidebarHeader`, `SidebarInput`, `SidebarInset`, `SidebarMenu`, `SidebarMenuAction`, `SidebarMenuBadge`, `SidebarMenuButton`, `SidebarMenuItem`, `SidebarMenuSkeleton`, `SidebarMenuSub`, `SidebarMenuSubButton`, `SidebarMenuSubItem`, `SidebarProvider`, `SidebarRail`, `SidebarSeparator`, `SidebarTrigger`, `useSidebar` |
| `skeleton.tsx` | `Skeleton` |
| `sonner.tsx` | `Toaster` |
| `switch.tsx` | `Switch` |
| `table.tsx` | `Table`, `TableHeader`, `TableBody`, `TableFooter`, `TableHead`, `TableRow`, `TableCell`, `TableCaption` |
| `textarea.tsx` | `Textarea` |
| `toggle-group.tsx` | `ToggleGroup`, `ToggleGroupItem` |
| `toggle.tsx` | `Toggle`, `toggleVariants` |
| `tooltip.tsx` | `Tooltip`, `TooltipContent`, `TooltipProvider`, `TooltipTrigger` |

Key props and options:

- `Button` (`button.tsx`): `variant` is one of `default`, `outline`,
  `secondary`, `ghost`, `destructive`, `link`. `size` is one of `default`,
  `xs`, `sm`, `lg`, `icon`, `icon-xs`, `icon-sm`, `icon-lg`. `asChild` renders
  the child element in place of a `<button>`.
- `SheetContent` (`sheet.tsx`): `side` defaults to `"right"`.
  `showCloseButton` defaults to `true`.
- `DialogContent` (`dialog.tsx`): `showCloseButton` defaults to `true`.
- `InputGroupButton` (`input-group.tsx`): `variant` defaults to `"ghost"` and
  `size` defaults to `"xs"`.
- `Sidebar` (`sidebar.tsx`): `side` is `left` or `right`. `variant` is
  `sidebar`, `floating` or `inset`. `collapsible` is `offcanvas`, `icon` or
  `none`.
- `SidebarProvider` (`sidebar.tsx`): `defaultOpen` defaults to `true`. Pass
  `open` and `onOpenChange` to control it from outside.
- `useSidebar` (`sidebar.tsx`): returns `state`, `open`, `setOpen`,
  `openMobile`, `setOpenMobile`, `isMobile` and `toggleSidebar`.
- `TooltipProvider` (`tooltip.tsx`): `delayDuration` defaults to `0`.

## Invariants

- `useSidebar` throws `"useSidebar must be used within a SidebarProvider."`
  when there is no `SidebarProvider` above it (`sidebar.tsx:useSidebar`).
  `Sidebar` calls `useSidebar`, so it needs the provider too.
- `Sidebar` renders as a `Sheet` when `isMobile` is true, unless `collapsible`
  is `"none"`, which always renders a plain `div`. `SidebarProvider` reads
  `isMobile` from `useIsMobile()` in `web/src/hooks/use-mobile.ts` (768px
  breakpoint, `MOBILE_BREAKPOINT`) and passes it through context.
- `Toaster` reads the theme from `useTheme` in `web/src/lib/theme.ts`
  (`sonner.tsx:Toaster`).
- Files here that use `cn` import it from the `cn` package directly
  (`sonner.tsx` does not use it). App code imports it
  through `@/lib/utils`, which re-exports the same function.
- Primitives import each other with the `@/components/ui/...` alias. For
  example `sidebar.tsx` uses `Sheet`, `Tooltip`, `Button`, `Input`,
  `Separator` and `Skeleton`, and `toggle-group.tsx` uses `toggleVariants`.
- Components set a `data-slot` attribute (every file except `sonner.tsx`).
  Some class strings select on it, such as `in-data-[slot=dialog-content]`
  in `command.tsx`. Keep the attribute when you change a component.
- This directory holds no app logic. No file here imports from `@/lib/api`.

## Side Effects

- `SidebarProvider` writes the cookie `sidebar_state` on every `setOpen`
  call. The cookie uses `path=/` and a max age of 7 days
  (`sidebar.tsx:SIDEBAR_COOKIE_NAME`, `SIDEBAR_COOKIE_MAX_AGE`). No code in
  this directory reads the cookie back.
- `SidebarProvider` adds a `keydown` listener on `window` while mounted.
  Cmd+B or Ctrl+B toggles the sidebar and calls `preventDefault`
  (`sidebar.tsx:SIDEBAR_KEYBOARD_SHORTCUT`).
- `Toaster` mounts the `sonner` toast container. Toasts fired with `toast()`
  from the `sonner` package anywhere in the app show up in it.
- No network calls and no disk access.

## Verification

There is no test script. Run these from `web/`:

- Run: `pnpm build` (runs `tsc -b && vite build`)
- Run: `pnpm lint` (runs `oxlint`)
