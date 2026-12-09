import { TranscriptView } from "@/components/transcript-view";

export default async function SourcePage({ params }: PageProps<"/sources/[id]">) {
  const { id } = await params;
  return (
    <main id="content" tabIndex={-1} className="mx-auto w-full max-w-screen-2xl flex-1 px-4 py-8 outline-none sm:px-6 sm:py-12 lg:px-8">
      <TranscriptView sourceId={id} />
    </main>
  );
}
