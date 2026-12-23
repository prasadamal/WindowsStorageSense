/** What is going on right now, for the bar at the bottom of the window. */
import { create } from 'zustand';

const useWork = create((set) => ({
  works: [], // { id, label, state, seconds, changes, can_stop, silent_drives, done, total, stop() }
  put: (w) => set((s) => {
    const i = s.works.findIndex((x) => x.id === w.id);
    if (i < 0) return { works: [...s.works, w] };
    const works = [...s.works];
    works[i] = { ...works[i], ...w };
    return { works };
  }),
  remove: (id) => set((s) => ({ works: s.works.filter((w) => w.id !== id) })),
}));

export default useWork;
