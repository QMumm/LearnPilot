import { Route, Routes } from "react-router-dom";

import { AppShell } from "./components/layout";
import { CreateExamPage } from "./pages/CreateExam";
import { DashboardPage } from "./pages/Dashboard";
import { ExamOverviewPage } from "./pages/ExamOverview";
import { ExamPlayerPage } from "./pages/ExamPlayer";
import { ExamResultPage } from "./pages/ExamResult";
import { ExamsPage } from "./pages/Exams";
import { MaterialDetailPage } from "./pages/MaterialDetail";
import { MaterialsPage } from "./pages/Materials";
import { ReviewsPage, ReviewSessionPage } from "./pages/Reviews";
import { NotFoundPage, SettingsPage } from "./pages/Settings";
import { TrainingPage } from "./pages/Training";
import { TrainingSessionPage } from "./pages/TrainingSession";
import { WeaknessPage } from "./pages/Weakness";

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<DashboardPage />} />
        <Route path="materials" element={<MaterialsPage />} />
        <Route path="materials/:id" element={<MaterialDetailPage />} />
        <Route path="exams" element={<ExamsPage />} />
        <Route path="exams/new" element={<CreateExamPage />} />
        <Route path="exams/:id" element={<ExamOverviewPage />} />
        <Route path="attempts/:attemptId/play" element={<ExamPlayerPage />} />
        <Route path="attempts/:attemptId/report" element={<ExamResultPage />} />
        <Route path="weakness" element={<WeaknessPage />} />
        <Route path="reviews" element={<ReviewsPage />} />
        <Route path="reviews/:id" element={<ReviewSessionPage />} />
        <Route path="training" element={<TrainingPage />} />
        <Route path="training/:id" element={<TrainingSessionPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
