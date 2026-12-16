import Link from "next/link";
import React from "react";

// Shown for a share link that does not exist or no longer exists,
// and for any other unknown page. Before, such a link opened an empty map
// without a word.
const NotFound = () => (
  <main className="flex items-center justify-center w-full h-screen p-6">
    <div className="flex flex-col max-w-md gap-3 text-center">
      <h1 className="text-xl font-semibold">This link leads nowhere</h1>
      <p className="text-sm text-gray-600">
        The shared search does not exist or is no longer available. Check the
        link, or start a new search.
      </p>
      <Link href="/" className="text-sm underline">
        Start a new search
      </Link>
    </div>
  </main>
);

export default NotFound;
