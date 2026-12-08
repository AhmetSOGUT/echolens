import { TranscriptView } from "@/components/transcript-view";

export default async function SourcePage({ params }: PageProps<"/sources/[id]">) {
  const { id } = await params;
  return (
    <main id="content" tabIndex={-1} className="mx-auto w-full max-w-3xl flex-1 px-4 py-8 outline-none sm:px-6 sm:py-12">
      <TranscriptView sourceId={id} />
    </main>
  );
}
