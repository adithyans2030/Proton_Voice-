import { GraduationCap, LogOut, User as UserIcon } from "lucide-react"
import { Outlet } from "react-router-dom"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ThemeToggle } from "@/design-system/ThemeToggle"
import { useAuthStatus, useLogout } from "@/features/auth/hooks"

/** The signed-in chrome: a slim top bar for now (user menu, theme). The collection sidebar and
 * chat layout are added in Milestone C — this just needs to work end to end first. */
export function AppShell() {
  const status = useAuthStatus()
  const logout = useLogout()
  const user = status.data?.user

  return (
    <div className="bg-background flex min-h-svh flex-col">
      <header className="border-border flex h-14 items-center justify-between border-b px-4">
        <div className="flex items-center gap-2 font-semibold">
          <GraduationCap className="size-5" />
          StudyBot
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          {user && (
            <DropdownMenu>
              <DropdownMenuTrigger
                className="rounded-full"
                aria-label={`Account: ${user.username}`}
              >
                <Avatar className="size-8">
                  <AvatarFallback>{user.username.slice(0, 2).toUpperCase()}</AvatarFallback>
                </Avatar>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuLabel className="flex items-center gap-2 font-normal">
                  <UserIcon className="text-muted-foreground size-4" />
                  {user.username}
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => logout.mutate()} disabled={logout.isPending}>
                  <LogOut /> Sign out
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>
      </header>
      <main className="flex-1">
        <Outlet />
      </main>
    </div>
  )
}
