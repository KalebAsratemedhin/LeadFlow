import { DashboardProvider } from "@/components/dashboard";
import { Sidebar } from "@/components/shell";

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return (
    <DashboardProvider>
      <div className="flex h-screen overflow-hidden">
        <Sidebar />
        <main className="flex min-w-0 flex-1 flex-col bg-zinc-50">{children}</main>
      </div>
    </DashboardProvider>
  );
}
