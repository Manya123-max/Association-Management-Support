import React from 'react';
import { Sidebar } from '../components/shared/Sidebar';
import { Header } from '../components/shared/Header';

export function MainLayout({ children, onSimulateInflux }) {
  return (
    <div className="bg-surface text-on-surface min-h-screen font-body-md text-body-md antialiased">
      <Sidebar />
      <Header onSimulateInflux={onSimulateInflux} />
      <div className="pl-nav-sidebar-w min-h-screen flex flex-col">
        <main className="relative pt-[92px] px-8 pb-10 flex-1 w-full bg-surface">
          <div className="flex flex-col w-full space-y-space-xl">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
