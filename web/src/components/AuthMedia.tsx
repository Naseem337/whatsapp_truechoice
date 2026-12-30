"use client";

import { useEffect, useState } from "react";
import { fetchBlobUrl } from "@/lib/api";

export interface MediaInfo {
  type: string; // image | audio | video | document | sticker
  url: string | null;
  mime_type?: string | null;
  filename?: string | null;
  file_size_label?: string;
  caption?: string;
  voice?: boolean;
  car_id?: string;
}

/** A photo, voice note, video or document from a chat. Protected files are loaded with the login token. */
export default function AuthMedia({ media }: { media: MediaInfo }) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const external = !!media.url && /^https?:\/\//.test(media.url); // e.g. a stock car photo

  useEffect(() => {
    if (!media.url || external) return;
    let url: string | null = null;
    let alive = true;
    fetchBlobUrl(media.url)
      .then((u) => {
        url = u;
        if (alive) setSrc(u);
        else URL.revokeObjectURL(u);
      })
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [media.url, external]);

  const shown = external ? media.url : src;
  if (!media.url || failed) {
    return <div className="text-xs italic opacity-70">[{media.voice ? "Voice note" : media.type} not available]</div>;
  }
  if (!shown) return <div className="text-xs opacity-60">Loading {media.voice ? "voice note" : media.type}…</div>;

  const caption = media.caption ? <div className="mt-1 whitespace-pre-wrap">{media.caption}</div> : null;
  if (media.type === "image" || media.type === "sticker") {
    return (
      <div>
        <a href={shown} target="_blank" rel="noreferrer">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={shown} alt={media.caption || "photo"} className="max-h-64 rounded-md" />
        </a>
        {caption}
      </div>
    );
  }
  if (media.type === "audio") {
    return (
      <div>
        <audio controls src={shown} className="max-w-full" />
        {caption}
      </div>
    );
  }
  if (media.type === "video") {
    return (
      <div>
        <video controls src={shown} className="max-h-64 rounded-md" />
        {caption}
      </div>
    );
  }
  return (
    <div>
      <a href={shown} download={media.filename || "file"} className="underline">
        📄 {media.filename || "Document"} {media.file_size_label ? `(${media.file_size_label})` : ""}
      </a>
      {caption}
    </div>
  );
}
