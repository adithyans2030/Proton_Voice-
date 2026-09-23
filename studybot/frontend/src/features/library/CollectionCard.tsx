import { FileText, MoreVertical, Trash2 } from "lucide-react"
import { Link } from "react-router-dom"
import { Badge } from "@/components/ui/badge"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { colorForCollection, collectionColorVar } from "@/design-system/collection-colors"
import type { Collection } from "./types"

export function CollectionCard({
  collection,
  processing,
  onDelete,
}: {
  collection: Collection
  processing: boolean
  onDelete: () => void
}) {
  const color = collectionColorVar(colorForCollection(collection.id))

  return (
    <Link
      to={`/app/c/${collection.id}`}
      className="group border-border bg-card focus-visible:ring-ring relative flex flex-col gap-3 rounded-lg border p-4 transition-shadow hover:shadow-md focus-visible:ring-2 focus-visible:outline-none"
    >
      <div className="flex items-start justify-between">
        <div
          className="flex size-10 items-center justify-center rounded-md text-white"
          style={{ backgroundColor: color }}
          aria-hidden
        >
          <FileText className="size-5" />
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger
            onClick={(e) => e.preventDefault()}
            className="text-muted-foreground hover:text-foreground hover:bg-muted rounded-md p-1 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100"
            aria-label={`More actions for ${collection.name}`}
          >
            <MoreVertical className="size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" onClick={(e) => e.preventDefault()}>
            <DropdownMenuItem variant="destructive" onSelect={onDelete}>
              <Trash2 /> Delete collection
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <div>
        <h3 className="line-clamp-1 font-medium">{collection.name}</h3>
        <p className="text-muted-foreground mt-0.5 text-sm">
          {collection.documents} document{collection.documents === 1 ? "" : "s"}
        </p>
      </div>

      {processing && (
        <Badge variant="secondary" className="w-fit">
          Indexing…
        </Badge>
      )}
    </Link>
  )
}
