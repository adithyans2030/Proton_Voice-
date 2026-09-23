import { ArrowLeft, MessageSquare, Plus } from "lucide-react"
import { useState } from "react"
import { Link, Navigate, useParams } from "react-router-dom"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { ConfirmDialog } from "@/design-system/ConfirmDialog"
import { colorForCollection, collectionColorVar } from "@/design-system/collection-colors"
import { useActiveJobs } from "@/features/jobs/hooks"
import { AddMaterialDialog } from "./AddMaterialDialog"
import { DocumentRow } from "./DocumentRow"
import { useCollections, useDeleteDocument, useDocuments, useReindexDocument } from "./hooks"
import { UploadQueueList } from "./UploadQueueList"
import { useUploadQueue } from "./useUploadQueue"

export function CollectionDetailPage() {
  const { collectionId } = useParams<{ collectionId: string }>()
  const collections = useCollections()
  const collection = collections.data?.find((c) => c.id === Number(collectionId))
  const documents = useDocuments(collection?.name)
  const activeJobs = useActiveJobs()
  const deleteDocument = useDeleteDocument()
  const reindexDocument = useReindexDocument()
  const uploadQueue = useUploadQueue()
  const [addOpen, setAddOpen] = useState(false)
  const [deleting, setDeleting] = useState<{ id: number; title: string } | null>(null)

  const reindexingIds = new Set(
    (activeJobs.data ?? [])
      .filter((j) => (j.status === "pending" || j.status === "running") && j.kind === "reindex")
      .map((j) => j.document_id)
      .filter((id): id is number => id !== null),
  )

  if (collections.isSuccess && !collection) return <Navigate to="/app" replace />

  return (
    <div className="mx-auto max-w-3xl space-y-6 p-6">
      <Link
        to="/app"
        className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-sm"
      >
        <ArrowLeft className="size-4" /> Collections
      </Link>

      {collection ? (
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className="size-3 shrink-0 rounded-full"
              style={{ backgroundColor: collectionColorVar(colorForCollection(collection.id)) }}
              aria-hidden
            />
            <div>
              <h1 className="text-2xl font-semibold">{collection.name}</h1>
              <p className="text-muted-foreground text-sm">
                {collection.documents} document{collection.documents === 1 ? "" : "s"} ·{" "}
                {collection.chunks} passages
              </p>
            </div>
          </div>
          <div className="flex gap-2">
            <Button asChild variant="outline">
              <Link to={`/app/chat?collection=${encodeURIComponent(collection.name)}`}>
                <MessageSquare /> Ask
              </Link>
            </Button>
            <Button onClick={() => setAddOpen(true)}>
              <Plus /> Add material
            </Button>
          </div>
        </header>
      ) : (
        <Skeleton className="h-9 w-64" />
      )}

      <UploadQueueList
        items={uploadQueue.items}
        onCancel={uploadQueue.cancel}
        onDismiss={uploadQueue.dismiss}
        onJobUpdate={uploadQueue.onJobUpdate}
      />

      {documents.isPending ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-16 rounded-md" />
          ))}
        </div>
      ) : documents.data && documents.data.length > 0 ? (
        <ul className="space-y-2">
          {documents.data.map((doc) => (
            <DocumentRow
              key={doc.id}
              document={doc}
              reindexing={reindexingIds.has(doc.id)}
              onReindex={() => reindexDocument.mutate(doc.id)}
              onDelete={() => setDeleting({ id: doc.id, title: doc.title })}
            />
          ))}
        </ul>
      ) : (
        <div className="border-border rounded-lg border border-dashed p-10 text-center">
          <p className="text-muted-foreground text-sm">No documents in this collection yet.</p>
        </div>
      )}

      {collection && (
        <AddMaterialDialog
          open={addOpen}
          onOpenChange={setAddOpen}
          defaultCollection={collection.name}
          onUpload={(files) => {
            for (const file of files) uploadQueue.start(file, collection.name)
          }}
        />
      )}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete "${deleting?.title}"?`}
        description="This removes it from your library. This can't be undone."
        onConfirm={() => {
          if (deleting) deleteDocument.mutate(deleting.id)
          setDeleting(null)
        }}
      />
    </div>
  )
}
