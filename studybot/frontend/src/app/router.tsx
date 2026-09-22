import { createBrowserRouter } from "react-router-dom"
import { FoundationsPage } from "@/design-system/FoundationsPage"

/** Milestone A: tooling and the design system only, so the one route is the foundations page.
 * Auth, the dashboard and the collection workspace replace this in the milestones that build
 * them (see PLAN.md's frontend-react tracker). */
export const router = createBrowserRouter([
  {
    path: "/",
    element: <FoundationsPage />,
  },
])
