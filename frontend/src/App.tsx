import { Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { ContainerDetailPage } from './pages/ContainerDetailPage';
import { AttentionPage } from './pages/AttentionPage';
import { JobsPage } from './pages/JobsPage';
import { OverviewPage } from './pages/OverviewPage';
import { SettingsPage } from './pages/SettingsPage';
import { StackPage } from './pages/StackPage';

export function App(): React.ReactElement {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/stacks/:project" element={<StackPage />} />
        <Route path="/containers/:id" element={<ContainerDetailPage />} />
        <Route path="/attention" element={<AttentionPage />} />
        <Route path="/jobs" element={<JobsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<OverviewPage />} />
      </Route>
    </Routes>
  );
}
