import { TranscriptView } from "@/components/transcript-view";

export default async function SourcePage({ params }: PageProps<"/sources/[id]">) {
  const { id } = await params;
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-6 py-16">
      <TranscriptView sourceId={id} />
    </main>
  );
}
