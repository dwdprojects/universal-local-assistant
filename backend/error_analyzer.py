"""Penganalisis Error Aplikasi Mobile (Flutter/Dart 3.x & Kotlin/Android) — 100% Lokal.

Mendeteksi stack trace, compiler error, dan runtime exception populer pada proyek
Flutter (termasuk Flutter 3.50 / Dart 3.14) dan Kotlin/Android, lalu menghasilkan:
- Diagnosa akar penyebab yang jelas dalam Bahasa Indonesia.
- Langkah perbaikan terstruktur + contoh kode fix.
- Kata kunci query bersih untuk diteruskan ke Online Docs Searcher atau Local LLM.
"""

from __future__ import annotations

import re
from typing import Any


ERROR_PATTERNS: list[dict[str, Any]] = [
    {
        "id": "flutter_renderflex_overflow",
        "language": "dart",
        "pattern": r"RenderFlex overflowed by|A RenderFlex overflowed",
        "title": "Flutter Layout Overflow (RenderFlex overflowed)",
        "root_cause": "Widget anak di dalam `Row` atau `Column` melebihi lebar/tinggi layar yang tersedia.",
        "steps": [
            "Bungkus widget teks atau kontainer yang melebar dengan `Expanded` atau `Flexible` di dalam `Row`/`Column`.",
            "Jika konten vertikal panjang (mis. halaman form saat keyboard muncul), bungkus dengan `SingleChildScrollView`.",
            "Untuk `Text` panjang di dalam `Row`, tambahkan `overflow: TextOverflow.ellipsis` dan `maxLines: 1`.",
        ],
        "fix_code": (
            "Row(\n"
            "  children: [\n"
            "    const Icon(Icons.info_outline),\n"
            "    const SizedBox(width: 8),\n"
            "    Expanded(\n"
            "      child: Text(\n"
            "        'Teks panjang yang aman dari RenderFlex overflow',\n"
            "        overflow: TextOverflow.ellipsis,\n"
            "      ),\n"
            "    ),\n"
            "  ],\n"
            ")"
        ),
        "search_query": "Flutter RenderFlex overflowed Expanded SingleChildScrollView",
    },
    {
        "id": "flutter_unbounded_height",
        "language": "dart",
        "pattern": r"Vertical viewport was given unbounded height|Horizontal viewport was given unbounded width",
        "title": "Flutter Unbounded Viewport Constraint",
        "root_cause": "`ListView`, `GridView`, atau `CustomScrollView` diletakkan langsung di dalam `Column`/`Row` tanpa batas ukuran.",
        "steps": [
            "Bungkus `ListView` di dalam `Expanded` agar mengambil sisa ruang `Column` secara terbatas.",
            "Alternatif: gunakan `SizedBox(height: ...)` bila tinggi daftar bersifat tetap.",
            "Hindari `shrinkWrap: true` untuk daftar panjang karena merender semua item sekaligus (berat untuk performa).",
        ],
        "fix_code": (
            "Column(\n"
            "  children: [\n"
            "    const Text('Daftar Item'),\n"
            "    Expanded(\n"
            "      child: ListView.builder(\n"
            "        itemCount: items.length,\n"
            "        itemBuilder: (context, index) => ListTile(title: Text(items[index])),\n"
            "      ),\n"
            "    ),\n"
            "  ],\n"
            ")"
        ),
        "search_query": "Flutter Vertical viewport was given unbounded height ListView Column",
    },
    {
        "id": "flutter_setstate_after_dispose",
        "language": "dart",
        "pattern": r"setState\(\) called after dispose\(\)|Unhandled Exception:.*after dispose",
        "title": "Flutter setState() Dipanggil Setelah Widget Di-Dispose",
        "root_cause": "Operasi `async` (seperti HTTP fetch atau Timer) selesai setelah user pindah halaman, lalu memanggil `setState` pada `State` yang sudah dihancurkan.",
        "steps": [
            "Selalu cek `if (!mounted) return;` tepat setelah setiap `await` sebelum memanggil `setState()` atau memakai `context`.",
            "Batalkan `StreamSubscription`, `Timer`, dan `TextEditingController` di dalam `dispose()`.",
        ],
        "fix_code": (
            "Future<void> loadData() async {\n"
            "  final data = await repository.fetchItems();\n"
            "  if (!mounted) return; // Cegah setState setelah dispose\n"
            "  setState(() {\n"
            "    _items = data;\n"
            "  });\n"
            "}"
        ),
        "search_query": "Flutter setState called after dispose mounted check",
    },
    {
        "id": "dart_late_init_error",
        "language": "dart",
        "pattern": r"LateInitializationError:\s*Field\s+.+\s+has not been initialized",
        "title": "Dart LateInitializationError",
        "root_cause": "Variabel bertipe `late` diakses sebelum diberi nilai (mis. inisialisasi dilakukan secara async di `initState`, tapi `build()` sudah membacanya duluan).",
        "steps": [
            "Ubah variabel `late T` menjadi nullable `T?` dan tangani kondisi `null` (mis. tampilkan loading) di UI.",
            "Atau pastikan inisialisasi sinkron selesai di `initState()` sebelum `build()` berjalan.",
        ],
        "fix_code": (
            "UserProfile? _profile; // Lebih aman daripada `late UserProfile _profile`\n\n"
            "Widget buildProfile() {\n"
            "  final profile = _profile;\n"
            "  if (profile == null) return const CircularProgressIndicator();\n"
            "  return Text(profile.name);\n"
            "}"
        ),
        "search_query": "Dart Flutter LateInitializationError Field has not been initialized",
    },
    {
        "id": "flutter_parent_data_widget",
        "language": "dart",
        "pattern": r"Incorrect use of ParentDataWidget",
        "title": "Flutter Incorrect use of ParentDataWidget",
        "root_cause": "Widget seperti `Expanded`, `Flexible`, atau `Positioned` tidak berada langsung di bawah parent yang sesuai (`Row`/`Column`/`Flex` atau `Stack`).",
        "steps": [
            "Pastikan `Expanded` / `Flexible` adalah anak langsung dari `Row`, `Column`, atau `Flex` (bukan dibungkus `Padding`/`Container` di luarnya).",
            "Pastikan `Positioned` adalah anak langsung dari `Stack`.",
        ],
        "fix_code": (
            "Row(\n"
            "  children: [\n"
            "    Expanded( // Benar: Expanded langsung di bawah Row, Padding di dalam\n"
            "      child: Padding(\n"
            "        padding: const EdgeInsets.all(8),\n"
            "        child: Text('Aman'),\n"
            "      ),\n"
            "    ),\n"
            "  ],\n"
            ")"
        ),
        "search_query": "Flutter Incorrect use of ParentDataWidget Expanded Positioned",
    },
    {
        "id": "flutter_pub_version_solving",
        "language": "dart",
        "pattern": r"version solving failed|Because .+ depends on .+ incompatible",
        "title": "Konflik Versi Dependensi pubspec.yaml (version solving failed)",
        "root_cause": "Dua package di `pubspec.yaml` membutuhkan rentang versi dependensi transisi atau versi Dart/Flutter SDK yang saling bertabrakan.",
        "steps": [
            "Jalankan `flutter pub outdated` untuk melihat versi terbaru yang kompatibel dengan Flutter 3.50 / Dart 3.14.",
            "Jalankan `flutter pub upgrade --major-versions` untuk memperbarui package lama secara serentak.",
            "Jika konflik hanya sementara pada satu transitive dependency, periksa `pub.dev` untuk versi terbaru package pemicu.",
        ],
        "fix_code": (
            "# Jalankan di terminal proyek Flutter Anda:\n"
            "flutter pub outdated\n"
            "flutter pub upgrade --major-versions\n"
            "flutter pub get"
        ),
        "search_query": "Flutter pub get version solving failed pubspec dependency conflict",
    },
    {
        "id": "dart_type_null_subtype",
        "language": "dart",
        "pattern": r"type 'Null' is not a subtype of type|is not a subtype of type",
        "title": "Dart Runtime Type Cast Error (Null / Type Mismatch)",
        "root_cause": "Parsing JSON atau cast `as String`/`as int` menerima nilai `null` atau tipe berbeda dari API/map.",
        "steps": [
            "Hindari cast paksa `json['name'] as String`; gunakan `json['name'] as String? ?? ''`.",
            "Untuk angka JSON yang kadang `int` atau `double`, gunakan `(json['price'] as num?)?.toDouble() ?? 0.0`.",
        ],
        "fix_code": (
            "factory Product.fromJson(Map<String, dynamic> json) {\n"
            "  return Product(\n"
            "    id: json['id']?.toString() ?? '',\n"
            "    name: (json['name'] as String?) ?? 'Tanpa Nama',\n"
            "    price: (json['price'] as num?)?.toDouble() ?? 0.0,\n"
            "  );\n"
            "}"
        ),
        "search_query": "Dart Flutter type Null is not a subtype of type fromJson",
    },
    {
        "id": "flutter_bloc_emit_after_close",
        "language": "dart",
        "pattern": r"Cannot emit new states after calling close|Bad state:\s*Cannot emit",
        "title": "Flutter BLoC/Cubit: emit() Dipanggil Setelah Cubit/BLoC Di-close",
        "root_cause": "Operasi `async` (`await`) di dalam `Cubit`/`Bloc` selesai setelah halaman ditutup (`BlocProvider` sudah memanggil `close()`), lalu kode tetap memanggil `emit(...)`.",
        "steps": [
            "Tambahkan `if (isClosed) return;` tepat setelah setiap `await` sebelum memanggil `emit(...)`.",
            "Jika memakai `StreamSubscription` di dalam Cubit/BLoC, pastikan membatalkannya di override `close()`.",
        ],
        "fix_code": (
            "Future<void> loadProfile() async {\n"
            "  emit(state.copyWith(isLoading: true));\n"
            "  final result = await getProfileUseCase();\n"
            "  if (isClosed) return; // Cegah error 'Cannot emit new states after calling close'\n"
            "  result.fold(\n"
            "    (err) => emit(state.copyWith(isLoading: false, error: err.message)),\n"
            "    (data) => emit(state.copyWith(isLoading: false, profile: data)),\n"
            "  );\n"
            "}"
        ),
        "search_query": "flutter_bloc Cubit Cannot emit new states after calling close isClosed",
    },
    {
        "id": "flutter_bloc_provider_not_found",
        "language": "dart",
        "pattern": r"ProviderNotFoundException|Could not find the correct Provider<[^>]+(?:Cubit|Bloc)",
        "title": "Flutter BLoC/Cubit: ProviderNotFoundException (Cubit/BLoC Tidak Ditemukan di Context)",
        "root_cause": "`context.read<MyCubit>()` atau `BlocBuilder<MyCubit, ...>` dipanggil menggunakan `BuildContext` yang berada di atas (atau sejajar dengan) `BlocProvider`, atau halaman tujuan navigasi (`Navigator.push`) tidak dibungkus `BlocProvider.value`.",
        "steps": [
            "Pastikan `BlocProvider` membungkus widget anak di atas tempat `context.read` / `BlocBuilder` dipakai.",
            "Jika `BlocProvider` dan pemanggil `context.read` ada di method `build()` yang sama, pisahkan child ke widget terpisah atau bungkus dengan `Builder(builder: (innerContext) => ...)`.",
            "Saat pindah halaman dengan `Navigator.push` dan ingin membawa instance Cubit yang sama, teruskan via `BlocProvider.value(value: context.read<MyCubit>(), child: NextPage())`.",
        ],
        "fix_code": (
            "BlocProvider(\n"
            "  create: (_) => CounterCubit(),\n"
            "  // Gunakan Builder atau Widget anak terpisah agar BuildContext berada di bawah BlocProvider\n"
            "  child: Builder(\n"
            "    builder: (innerContext) => ElevatedButton(\n"
            "      onPressed: () => innerContext.read<CounterCubit>().increment(),\n"
            "      child: const Text('Tambah'),\n"
            "    ),\n"
            "  ),\n"
            ")"
        ),
        "search_query": "flutter_bloc ProviderNotFoundException Could not find the correct Provider Cubit",
    },
    {
        "id": "kotlin_network_main_thread",
        "language": "kotlin",
        "pattern": r"NetworkOnMainThreadException",
        "title": "Android NetworkOnMainThreadException (Kotlin)",
        "root_cause": "Operasi HTTP/jaringan dipanggil langsung di Main/UI Thread Android, yang diblokir oleh OS agar UI tidak freeze.",
        "steps": [
            "Pindahkan pemanggilan jaringan ke `withContext(Dispatchers.IO)` di dalam `suspend fun`.",
            "Panggil dari `viewModelScope.launch { ... }` atau `lifecycleScope.launch { ... }`.",
        ],
        "fix_code": (
            "suspend fun fetchApi(url: String): String = withContext(Dispatchers.IO) {\n"
            "    java.net.URL(url).readText()\n"
            "}"
        ),
        "search_query": "Android Kotlin NetworkOnMainThreadException Coroutines Dispatchers.IO",
    },
    {
        "id": "kotlin_uninitialized_lateinit",
        "language": "kotlin",
        "pattern": r"UninitializedPropertyAccessException:\s*lateinit property",
        "title": "Kotlin UninitializedPropertyAccessException (lateinit)",
        "root_cause": "Properti `lateinit var` dibaca sebelum diinisialisasi.",
        "steps": [
            "Cek dulu memakai `if (::namaProp.isInitialized)` sebelum mengaksesnya.",
            "Atau ubah menjadi properti nullable `var prop: Tipe? = null` agar lebih aman.",
        ],
        "fix_code": (
            "if (::adapter.isInitialized) {\n"
            "    adapter.notifyDataSetChanged()\n"
            "}"
        ),
        "search_query": "Kotlin UninitializedPropertyAccessException lateinit property has not been initialized",
    },
    {
        "id": "kotlin_gradle_jvm_duplicate",
        "language": "kotlin",
        "pattern": r"Duplicate class |Cannot inline bytecode built with JVM target|Inconsistent JVM-target|Unresolved reference:",
        "title": "Kotlin / Gradle Build & Dependency Error",
        "root_cause": "Ketidakcocokan versi `jvmTarget` (Java vs Kotlin compiler), konflik library ganda di `build.gradle.kts`, atau import/dependency belum tersinkronisasi.",
        "steps": [
            "Samakan `compileOptions` Java dan `kotlinOptions.jvmTarget` (mis. sama-sama `17`) di `app/build.gradle.kts`.",
            "Untuk `Duplicate class`, exclude modul lama yang bentrok pada deklarasi `implementation(...) { exclude(...) }`.",
            "Untuk `Unresolved reference`, cek nama import & jalankan Gradle Sync.",
        ],
        "fix_code": (
            "android {\n"
            "    compileOptions {\n"
            "        sourceCompatibility = JavaVersion.VERSION_17\n"
            "        targetCompatibility = JavaVersion.VERSION_17\n"
            "    }\n"
            "    kotlinOptions {\n"
            "        jvmTarget = \"17\"\n"
            "    }\n"
            "}"
        ),
        "search_query": "Android Kotlin Gradle jvmTarget mismatch Duplicate class build.gradle.kts",
    },
]


class MobileErrorAnalyzer:
    """Penganalisis error mobile lokal (Flutter/Dart & Kotlin/Android)."""

    def analyze_text(self, text: str) -> dict[str, Any] | None:
        """Mencocokkan pesan error/stack trace user terhadap katalog diagnosa lokal."""
        raw = (text or "").strip()
        if not raw:
            return None

        for rule in ERROR_PATTERNS:
            if re.search(rule["pattern"], raw, re.IGNORECASE):
                steps_md = "\n".join(f"{i}. {s}" for i, s in enumerate(rule["steps"], start=1))
                answer = (
                    f"**Diagnosa Error Lokal: {rule['title']}**\n\n"
                    f"**Akar Penyebab:** {rule['root_cause']}\n\n"
                    f"**Langkah Perbaikan:**\n{steps_md}"
                )
                return {
                    "detected": True,
                    "error_id": rule["id"],
                    "language": rule["language"],
                    "title": rule["title"],
                    "answer": answer,
                    "fix_code": rule["fix_code"],
                    "search_query": rule["search_query"],
                }
        return None

