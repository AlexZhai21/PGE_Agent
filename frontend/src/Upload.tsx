import { useState, useRef } from "react";
import {
  UploadCloud,
  Pencil,
  UtilityPole,
  ArrowRight,
  Zap,
  MapPin,
} from "lucide-react";
export function UploadPage({
  start,
}: {
  start: (source: "upload" | "manual" | "sample", file?: File) => void;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);
  async function choose(files: FileList | null) {
    if (!files?.length) return;
    const file = files[0];
    try {
      if (
        files.length !== 1 ||
        !/\.pdf$/i.test(file.name) ||
        !(await file.slice(0, 1024).text()).includes("%PDF-")
      ) {
        setError("Choose one valid PDF file.");
        return;
      }
      start("upload", file);
    } catch {
      setError("This file could not be read. Try another PDF.");
    }
  }
  return (
    <>
      <Intro
        title="Create a project forecast"
        detail="Start with an Advance Authorization (AA), then review the inputs for your forecast."
      />
      <div className="intake">
        <section className="panel upload">
          <h2>Upload your AA</h2>
          <p>Choose the project’s Advance Authorization document.</p>
          <div
            className={"drop " + (over ? "over" : "")}
            onDragOver={(e) => {
              e.preventDefault();
              setOver(true);
            }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setOver(false);
              void choose(e.dataTransfer.files);
            }}
          >
            <span className="cloud">
              <UploadCloud size={35} />
            </span>
            <strong>Drop your AA PDF here</strong>
            <button className="primary" onClick={() => picker.current?.click()}>
              Browse files
            </button>
            <input
              ref={picker}
              aria-label="Choose AA PDF"
              type="file"
              accept="application/pdf,.pdf"
              hidden
              onChange={(e) => {
                void choose(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
          {error && <p role="alert">{error}</p>}
          <p className="note">
            PDF up to 20 MB. Review the extracted values before forecasting.
          </p>
          <div className="manual">
            <button className="link" onClick={() => start("manual")}>
              <Pencil size={16} />
              Enter project information manually
            </button>
          </div>
        </section>
        <aside className="sample panel">
          <div className="landscape" aria-hidden="true">
            <UtilityPole className="pole p1" />
            <UtilityPole className="pole p2" />
            <UtilityPole className="pole p3" />
          </div>
          <div className="samplebody">
            <span className="kicker">Sample project</span>
            <h2>North Valley Rebuild</h2>
            <p>
              Explore the forecast workflow with a prefilled transmission-line
              project.
            </p>
            <div className="facts">
              <span>
                <Zap />
                115 kV
              </span>
              <span>
                <MapPin />
                42 locations
              </span>
            </div>
            <button className="outline" onClick={() => start("sample")}>
              Try North Valley sample <ArrowRight />
            </button>
          </div>
        </aside>
      </div>
    </>
  );
}
export function Intro({ title, detail }: { title: string; detail: string }) {
  return (
    <header className="intro">
      <h1>{title}</h1>
      <p>{detail}</p>
    </header>
  );
}
