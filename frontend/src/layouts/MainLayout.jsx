import React, { useState } from 'react';
import { Sidebar } from '../components/shared/Sidebar';
import { Header } from '../components/shared/Header';

export function MainLayout({ children, onSimulateInflux }) {
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);

  const toggleSidebar = () => {
    setIsSidebarOpen(prev => !prev);
  };

  return (
    <div className="bg-rn-bg text-rn-ink min-h-screen antialiased relative font-poppins">
      {/* Mobile/Tablet Backdrop Overlay */}
      {isSidebarOpen && (
        <div
          onClick={() => setIsSidebarOpen(false)}
          className="fixed inset-0 bg-slate-900/20 backdrop-blur-2xs z-40 lg:hidden transition-opacity"
        />
      )}

      <Sidebar isOpen={isSidebarOpen} onToggle={toggleSidebar} onClose={() => setIsSidebarOpen(false)} />
      <Header
        onSimulateInflux={onSimulateInflux}
        isSidebarOpen={isSidebarOpen}
        toggleSidebar={toggleSidebar}
      />
      <div className={`${isSidebarOpen ? 'lg:pl-[248px]' : 'pl-0'} min-h-screen flex flex-col transition-all duration-300 ease-in-out`}>
        <main className="relative pt-[84px] px-6 pb-12 flex-1 w-full">
          <div className="flex flex-col w-full max-w-[1440px] mx-auto">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
