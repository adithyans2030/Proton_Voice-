import { GraduationCap } from "lucide-react"
import { ThemeToggle } from "@/design-system/ThemeToggle"

/** Split layout on desktop (message left, form right), single column on mobile, per the "calm
 * focus" principle — one thing to look at, no dashboard chrome before you're signed in. */
export function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="bg-background grid min-h-svh lg:grid-cols-2">
      <div className="bg-primary text-primary-foreground hidden flex-col justify-between p-10 lg:flex">
        <div className="flex items-center gap-2 text-lg font-semibold">
          <GraduationCap className="size-6" />
          StudyBot
        </div>
        <div className="max-w-sm">
          <p className="text-2xl font-medium text-balance">
            Ask your notes anything. Get answers with sources.
          </p>
          <p className="text-primary-foreground mt-3 text-sm">
            Upload your PDFs, slides and docs. StudyBot answers only from what you gave it, and
            always shows you exactly where it found it.
          </p>
        </div>
        {/* Full-opacity text-primary-foreground, not a dimmed /60: on the indigo panel, reducing
            opacity for visual hierarchy dropped these below WCAG AA (axe caught this — 3.29:1
            against the 4.5:1 body-text minimum). Size and position now carry the hierarchy instead. */}
        <p className="text-primary-foreground text-xs">Runs on your own PC. Nothing leaves it.</p>
      </div>

      <div className="flex flex-col p-6">
        <div className="flex items-center justify-between lg:justify-end">
          <div className="flex items-center gap-2 text-lg font-semibold lg:hidden">
            <GraduationCap className="size-6" />
            StudyBot
          </div>
          <ThemeToggle />
        </div>
        <div className="flex flex-1 items-center justify-center py-10">
          <div className="w-full max-w-sm">{children}</div>
        </div>
      </div>
    </div>
  )
}
