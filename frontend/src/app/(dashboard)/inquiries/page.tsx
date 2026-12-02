import { Suspense } from "react";

import { InquiryWorkspace } from "@/components/inquiries";

export default function AllInquiriesPage() {
  return (
    <Suspense>
      <InquiryWorkspace view="all" />
    </Suspense>
  );
}
