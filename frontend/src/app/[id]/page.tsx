import { notFound } from "next/navigation";
import React from "react";

import SessionInitializer from "@/components/SessionInitializer";
import { getSession } from "@/lib/apiServices";

import MapPage from "../page";

type Props = {
  params: Promise<{
    id: string;
  }>;
};

const SessionPage = async ({ params }: Props) => {
  const { id } = await params;
  const {
    props: { data, notFound: unknownLink },
  } = await getSession(id || "");
  if (unknownLink) notFound();

  return (
    <>
      <SessionInitializer data={data} />
      <MapPage />
    </>
  );
};

export default SessionPage;
