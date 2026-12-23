import { useEffect, useState } from 'react';
import { AppState, Keyboard, Pressable, SectionList, StyleSheet, Text, TextInput, View, useColorScheme } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { WebView } from 'react-native-webview';
import {
  emptyLanesMessage, findLanes, laneContext, laneFilters, laneGroups, lanePresentation, lanesInGroup, metrics, sourceNotice, themes,
} from '../../mobile/design.mjs';
import { watchWorkspace } from './workspace.mjs';

function configuredOrigin() {
  try {
    const url = new URL(process.env.EXPO_PUBLIC_PITWALL_URL);
    if (url.protocol === 'https:' && url.href === `${url.origin}/`) return url.origin;
  } catch {
    // The setup screen handles an absent or invalid URL.
  }
  return null;
}

const origin = configuredOrigin();

function Dashboard() {
  const theme = useColorScheme() === 'dark' ? themes.dark : themes.light;
  const [snapshot, setSnapshot] = useState();
  const [online, setOnline] = useState(null);
  const [screen, setScreen] = useState();
  const [foreground, setForeground] = useState(true);
  const [previewOnReturn, setPreviewOnReturn] = useState(false);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [searchFocused, setSearchFocused] = useState(false);

  function showScreen(next) {
    Keyboard.dismiss();
    setSearchFocused(false);
    setScreen(next);
  }

  useEffect(() => {
    if (!origin) return;
    const workspace = watchWorkspace(origin, (result) => {
      if (result) setSnapshot(result);
      setOnline(Boolean(result));
    });
    function syncLifecycle(state) {
      const active = state == null || state === 'active';
      setForeground(active);
      if (active) workspace.start();
      else {
        setPreviewOnReturn(true);
        workspace.stop();
      }
    }
    const lifecycle = AppState.addEventListener('change', syncLifecycle);
    syncLifecycle(AppState.currentState);
    return () => {
      lifecycle.remove();
      workspace.stop();
    };
  }, []);

  if (screen) {
    const query = new URLSearchParams({ view: screen.view });
    if (screen.view === 'terminal') {
      query.set('lane', screen.lane);
      if (screen.conversation !== undefined) query.set('conversation', screen.conversation);
      if (previewOnReturn) query.set('mode', 'preview');
    }
    const uri = `${origin}/?${query}`;
    return (
      <SafeAreaView style={[styles.root, { backgroundColor: theme.background }]}>
        <Pressable
          accessibilityRole="button"
          onPress={() => setScreen(undefined)}
          style={({ pressed }) => [
            styles.back, { borderColor: theme.border, backgroundColor: pressed ? theme.surfaceHover : theme.background },
          ]}
        >
          <Text style={[styles.mono, { color: theme.brandText }]}>‹ All agents</Text>
        </Pressable>
        {foreground && (
          <WebView
            source={{ uri }}
            originWhitelist={['*']}
            onShouldStartLoadWithRequest={(request) => new URL(request.url).origin === origin}
            onMessage={({ nativeEvent }) => {
              if (nativeEvent.data === `close-${screen.view}`) {
                setScreen(undefined);
              } else if (screen.view === 'recovery' || screen.view === 'launch' || screen.view === 'review') {
                const link = /^open-(recovery|launch|review)-terminal:(%[0-9]+,[0-9]+:[0-9]+,[0-9]+|pty-[a-f0-9]{32})(?::([a-f0-9]{64}|))?$/.exec(nativeEvent.data);
                if (link?.[1] === screen.view) {
                  setPreviewOnReturn(true);
                  setScreen({ view: 'terminal', lane: link[2], conversation: link[3] });
                }
              }
            }}
            setSupportMultipleWindows={false}
            allowsLinkPreview={false}
            style={{ backgroundColor: theme.background }}
          />
        )}
      </SafeAreaView>
    );
  }

  const lanes = snapshot?.lanes ?? [];
  const pendingReviews = lanes.filter((lane) => lane.result && !lane.result.reviewedAt).length;
  const actions = [
    ...(snapshot?.control || lanes.some((lane) => lane.result)
      ? [{ view: 'review', title: pendingReviews ? `Review ${pendingReviews}` : 'Review' }]
      : []),
    ...(snapshot?.control ? [
      { view: 'launch', title: 'New agent' },
      { view: 'recovery', title: 'Saved agents' },
    ] : []),
  ];
  const matches = findLanes(lanes, query, filter);
  const sections = Object.entries(laneGroups).map(([key, { label }]) => ({
    key,
    title: label,
    data: lanesInGroup(matches, key, filter),
  })).filter((section) => section.data.length);
  const notice = sourceNotice(snapshot?.sources);
  const statusColor = online === null ? theme.muted : online && !notice ? theme.success : theme.brandText;

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: theme.background }]}>
      <SectionList
        style={styles.root}
        contentContainerStyle={styles.content}
        sections={sections}
        stickySectionHeadersEnabled={false}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        keyExtractor={(item) => item.terminal ?? [item.workspace, item.name, item.agent].join('/')}
        ListHeaderComponent={
          <View style={styles.header}>
            <Text style={[styles.mono, styles.wordmark, { color: theme.muted }]}>
              <Text style={{ color: theme.brandText }}>❯</Text> Pitwall
            </Text>
            <View style={styles.heading}>
              <Text accessibilityRole="header" style={[styles.title, { color: theme.foreground }]}>
                {snapshot?.workspace ?? 'Agents'}
              </Text>
              {actions.length > 0 && (
                <View style={styles.actions}>
                  {actions.map(({ view, title }) => (
                    <Pressable
                      key={view}
                      accessibilityRole="button"
                      accessibilityLabel={title}
                      onPress={() => showScreen({ view })}
                      style={styles.action}
                    >
                      {({ pressed }) => (
                        <View style={[styles.actionFace, {
                          opacity: view === 'launch' && pressed ? 0.88 : 1,
                          backgroundColor: view === 'launch' ? theme.foreground
                            : view === 'review' || pressed ? theme.surfaceHover : 'transparent',
                          borderColor: view === 'review' ? theme.border : 'transparent',
                        }]}>
                          <Text style={[styles.actionText, {
                            color: view === 'launch' ? theme.background : view === 'review' ? theme.foreground : theme.muted,
                          }]}>
                            {view === 'launch' ? '+ ' : ''}{title}
                          </Text>
                        </View>
                      )}
                    </Pressable>
                  ))}
                </View>
              )}
            </View>
            <View style={styles.connection}>
              {origin && <View accessible={false} style={[styles.signal, { backgroundColor: statusColor }]} />}
              <Text style={[styles.mono, styles.connectionLabel, { color: statusColor }]}>
                {!origin
                  ? 'Set the HTTPS Pitwall URL in the app environment.'
                  : online === null
                    ? 'Connecting'
                    : online
                      ? notice || 'Live'
                      : 'Mac unavailable'}
              </Text>
            </View>
            {lanes.length > 0 && (
              <View style={styles.discovery}>
                <TextInput
                  accessibilityLabel="Find lanes"
                  placeholder="Find lanes"
                  value={query}
                  onChangeText={setQuery}
                  onFocus={() => setSearchFocused(true)}
                  onBlur={() => setSearchFocused(false)}
                  autoCapitalize="none"
                  autoCorrect={false}
                  spellCheck={false}
                  clearButtonMode="while-editing"
                  returnKeyType="search"
                  placeholderTextColor={theme.muted}
                  style={[styles.search, {
                    color: theme.foreground, backgroundColor: theme.surface,
                    borderColor: searchFocused ? theme.brandText : theme.inputBorder,
                  }]}
                />
                <View style={styles.filters}>
                  {Object.entries(laneFilters).map(([value, name]) => {
                    const selected = filter === value;
                    return (
                      <Pressable
                        key={value}
                        accessibilityRole="button"
                        accessibilityState={{ selected }}
                        onPress={() => setFilter(value)}
                        style={styles.action}
                      >
                        {({ pressed }) => (
                          <View style={[styles.actionFace, styles.filterFace, {
                            backgroundColor: selected || pressed ? theme.surfaceHover : 'transparent',
                            borderColor: selected ? theme.border : 'transparent',
                          }]}>
                            <Text style={[styles.actionText, styles.filterLabel, { color: selected ? theme.foreground : theme.muted }]}>{name}</Text>
                          </View>
                        )}
                      </Pressable>
                    );
                  })}
                </View>
              </View>
            )}
          </View>
        }
        ListEmptyComponent={snapshot ? <Text style={{ color: theme.muted }}>{emptyLanesMessage(lanes, filter)}</Text> : null}
        renderSectionHeader={({ section }) => (
          <Text accessibilityRole="header" style={[styles.mono, styles.section, { color: theme.muted }]}>
            {section.title}  {section.data.length}
          </Text>
        )}
        renderItem={({ item, index, section }) => {
          const [label, tone] = lanePresentation(item);
          const color = theme[tone === 'neutral' ? 'muted' : tone === 'warning' ? 'brandText' : tone];
          const context = laneContext(item);
          const accessibleName = [item.name, context, label, item.favorite && 'Favorite'].filter(Boolean).join(', ');
          const edge = [index === 0 && styles.firstLane, index === section.data.length - 1 && styles.lastLane];
          return (
            <Pressable
              accessibilityRole={item.terminal ? 'button' : undefined}
              accessibilityLabel={item.terminal ? accessibleName : undefined}
              disabled={!item.terminal}
              onPress={() => {
                setPreviewOnReturn(false);
                showScreen({ view: 'terminal', lane: item.terminal, conversation: item.conversation ?? '' });
              }}
              style={({ pressed }) => [
                styles.lane, ...edge, {
                  borderColor: theme.border, backgroundColor: pressed ? theme.surfaceHover : theme.surface,
                },
              ]}
            >
              {item.favorite ? (
                <Text accessible={false} allowFontScaling={false} style={[styles.star, { color: theme.brandText }]}>★</Text>
              ) : (
                <View style={[styles.marker, { borderColor: color, backgroundColor: tone === 'neutral' ? 'transparent' : color }]} />
              )}
              <View style={styles.copy}>
                <Text style={[styles.name, { color: theme.foreground }]}>{item.name}</Text>
                <Text style={[styles.metadata, { color: theme.muted }]}>{context}</Text>
              </View>
              <Text style={[styles.metadata, styles.state, { color, backgroundColor: `${color}14` }]}>{label}</Text>
            </Pressable>
          );
        }}
      />
    </SafeAreaView>
  );
}

export default function App() {
  return (
    <SafeAreaProvider>
      <Dashboard />
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  content: { alignSelf: 'center', width: '100%', maxWidth: 720, padding: 16 },
  header: { gap: 8, marginBottom: 8 },
  mono: { fontFamily: 'Menlo', fontSize: 12 },
  wordmark: { fontSize: 14, fontWeight: '600' },
  heading: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 5 },
  title: { flexGrow: 1, minWidth: '60%', maxWidth: '100%', fontSize: 34, fontWeight: '700', letterSpacing: -1 },
  action: { justifyContent: 'center', maxWidth: '100%', minWidth: metrics.control, minHeight: metrics.control },
  actionFace: {
    justifyContent: 'center', alignItems: 'center', minHeight: metrics.button, paddingHorizontal: metrics.controlPadding,
    borderWidth: 1, borderRadius: metrics.buttonRadius,
  },
  actionText: { fontSize: 14, fontWeight: '500' },
  connection: { flexDirection: 'row', alignItems: 'center', gap: 7 },
  connectionLabel: { flexShrink: 1 },
  signal: { width: metrics.signal, height: metrics.signal, borderRadius: metrics.signal / 2 },
  discovery: { marginTop: 6, gap: 6 },
  search: {
    minHeight: metrics.control + 2, paddingHorizontal: metrics.controlPadding, paddingVertical: 8,
    borderWidth: 1, borderRadius: metrics.radiusSm, fontSize: 16,
  },
  filters: { flexDirection: 'row', flexWrap: 'wrap', gap: 4 },
  filterFace: { minHeight: metrics.buttonSmall, paddingHorizontal: 10 },
  filterLabel: { textAlign: 'center', fontSize: 13 },
  section: { marginTop: 16, marginBottom: 6, textTransform: 'uppercase', fontWeight: '600' },
  lane: {
    flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 58, paddingHorizontal: 12, paddingVertical: 9,
    borderLeftWidth: 1, borderRightWidth: 1, borderBottomWidth: 1,
  },
  firstLane: { borderTopWidth: 1, borderTopLeftRadius: metrics.radius, borderTopRightRadius: metrics.radius },
  lastLane: { borderBottomLeftRadius: metrics.radius, borderBottomRightRadius: metrics.radius },
  marker: { width: metrics.signal, height: metrics.signal, borderWidth: 1, borderRadius: metrics.signal / 2 },
  star: { width: 9, fontSize: 10 },
  copy: { flex: 1, gap: 2 },
  name: { fontSize: 15, fontWeight: '600' },
  metadata: { fontSize: 12 },
  state: { maxWidth: '40%', borderRadius: metrics.radiusSm, paddingHorizontal: 6, paddingVertical: 3, textAlign: 'right' },
  back: { justifyContent: 'center', minHeight: metrics.control, paddingHorizontal: 16, borderBottomWidth: 1 },
});
