import { FolderPlus, Plus } from "lucide-react"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { ConfirmDialog } from "@/design-system/ConfirmDialog"
import { useAuthStatus } from "@/features/auth/hooks"
import { useActiveJobs } from "@/features/jobs/hooks"
import { AddMaterialDialog } from "@/features/library/AddMaterialDialog"
import { CollectionCard } from "@/features/library/CollectionCard"
import { useCollections, useDeleteCollection } from "@/features/library/hooks"
import { NewCollectionDialog } from "@/features/library/NewCollectionDialog"
import { UploadQueueList } from "@/features/library/UploadQueueList"
import { useUploadQueue } from "@/features/library/useUploadQueue"

function greeting(): string {
  const hour = new Date().getHours()
  if (hour < 5) return "Still up"
  if (hour < 12) return "Good morning"
  if (hour < 18) return "Good afternoon"
  return "Good evening"
}

export function DashboardPage() {
  const { data: authStatus } = useAuthStatus()
  const collections = useCollections()
  const activeJobs = useActiveJobs()
  const deleteCollection = useDeleteCollection()
  const uploadQueue = useUploadQueue()

  const [addOpen, setAddOpen] = useState(false)
  const [newCollectionOpen, setNewCollectionOpen] = useState(false)
  const [deleting, setDeleting] = useState<{ id: number; name: string } | null>(null)

  const processingCollections = new Set(
    (activeJobs.data ?? [])
      .filter((j) => j.status === "pending" || j.status === "running")
      .map((j) => j.collection),
  )

  return (
    <div className="mx-auto max-w-5xl space-y-8 p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">
            {greeting()}
            {authStatus?.user ? `, ${authStatus.user.username}` : ""}
          </h1>
          <p className="text-muted-foreground mt-0.5 text-sm">Your subjects and study material.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => setNewCollectionOpen(true)}>
            <FolderPlus /> New collection
          </Button>
          <Button onClick={() => setAddOpen(true)}>
            <Plus /> Add material
          </Button>
        </div>
      </header>

      <UploadQueueList
        items={uploadQueue.items}
        onCancel={uploadQueue.cancel}
        onDismiss={uploadQueue.dismiss}
        onJobUpdate={uploadQueue.onJobUpdate}
      />

      {collections.isPending ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-32 rounded-lg" />
          ))}
        </div>
      ) : collections.data && collections.data.length > 0 ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {collections.data.map((collection) => (
            <CollectionCard
              key={collection.id}
              collection={collection}
              processing={processingCollections.has(collection.name)}
              onDelete={() => setDeleting({ id: collection.id, name: collection.name })}
            />
          ))}
        </div>
      ) : (
        <div className="border-border flex flex-col items-center gap-3 rounded-lg border border-dashed p-12 text-center">
          <FolderPlus className="text-muted-foreground size-8" aria-hidden />
          <div>
            <p className="font-medium">Nothing here yet</p>
            <p className="text-muted-foreground mt-1 text-sm">
              Start by adding your notes — a collection is created for you automatically.
            </p>
          </div>
          <Button onClick={() => setAddOpen(true)}>
            <Plus /> Add material
          </Button>
        </div>
      )}

      <AddMaterialDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        onUpload={(files, collection) => {
          for (const file of files) uploadQueue.start(file, collection)
        }}
      />
      <NewCollectionDialog open={newCollectionOpen} onOpenChange={setNewCollectionOpen} />
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete "${deleting?.name}"?`}
        description="This permanently deletes the collection and every document in it. This can't be undone."
        onConfirm={() => {
          if (deleting) deleteCollection.mutate(deleting.id)
          setDeleting(null)
        }}
      />
    </div>
  )
}
