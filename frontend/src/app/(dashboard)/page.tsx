import { Suspense } from "react";

import { InquiryWorkspace } from "@/components/inquiries";

export default function InboxPage() {
  return (
    <Suspense>
      <InquiryWorkspace view="action" />
    </Suspense>
  );
}
