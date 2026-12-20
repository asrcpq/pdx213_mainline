# syntax=docker/dockerfile:1.7

# Stage 1 of the toolchain bootstrap: clang and lld built from pinned LLVM sources with Alpine's own gcc.
# Build: docker build -t pdx213-toolchain toolchain
# The base image is not pinned by digest yet; pin it after the first run.
FROM alpine:3.23 AS llvm

# Host compiler and the tools the LLVM build itself needs.
RUN apk add --no-cache build-base linux-headers cmake samurai python3 curl xz tar

ARG LLVM_VERSION=23.1.7
ARG LLVM_SHA256=dad1251bcc0b96000c6dc68097b571b7de9794cb77c30c0adbd35d297de6923c

# The tarball, the extracted sources and the build tree live in BuildKit cache mounts, so changing an option rebuilds only what it affects.
# Only the install tree ends up in the image layer.
# The default target triple is the one of Alpine's gcc, so clang finds the gcc runtime files for host programs.
RUN --mount=type=cache,id=pdx213-llvm-src,target=/src,sharing=locked \
    --mount=type=cache,id=pdx213-llvm-build,target=/build,sharing=locked \
    set -eu; \
    tarball="/src/llvm-project-${LLVM_VERSION}.src.tar.xz"; \
    srcdir="/src/llvm-project-${LLVM_VERSION}"; \
    if ! echo "${LLVM_SHA256}  ${tarball}" | sha256sum -c - >/dev/null 2>&1; then \
        rm -rf "${srcdir}"; \
        curl -fsSL -o "${tarball}" "https://github.com/llvm/llvm-project/releases/download/llvmorg-${LLVM_VERSION}/llvm-project-${LLVM_VERSION}.src.tar.xz"; \
        echo "${LLVM_SHA256}  ${tarball}" | sha256sum -c -; \
    fi; \
    if [ ! -d "${srcdir}" ]; then \
        rm -rf "${srcdir}.tmp"; \
        mkdir "${srcdir}.tmp"; \
        tar -xJf "${tarball}" -C "${srcdir}.tmp" --strip-components=1; \
        mv "${srcdir}.tmp" "${srcdir}"; \
    fi; \
    cmake -S "${srcdir}/llvm" -B /build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/opt/llvm \
        -DLLVM_DEFAULT_TARGET_TRIPLE="$(gcc -dumpmachine)" \
        -DLLVM_ENABLE_PROJECTS="clang;lld" \
        -DLLVM_TARGETS_TO_BUILD="host;AArch64" \
        -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF -DLLVM_INCLUDE_DOCS=OFF \
        -DCLANG_INCLUDE_TESTS=OFF \
        -DLLVM_ENABLE_ZLIB=OFF -DLLVM_ENABLE_ZSTD=OFF -DLLVM_ENABLE_LIBXML2=OFF -DLLVM_ENABLE_TERMINFO=OFF \
        -DLLVM_PARALLEL_LINK_JOBS=2; \
    cmake --build /build; \
    cmake --install /build --strip

# The musl sysroot for aarch64, built with the clang above: compiler-rt builtins, musl itself and the kernel UAPI headers.
FROM llvm AS sysroot

# Same pins as the llvm stage; compiler-rt must come from the release that built the compiler.
ARG LLVM_VERSION=23.1.7
ARG LLVM_SHA256=dad1251bcc0b96000c6dc68097b571b7de9794cb77c30c0adbd35d297de6923c
ARG MUSL_VERSION=1.2.5
ARG MUSL_SHA256=a9a118bbe84d8764da0ea0d28b3ab3fae8477fc7e4085d90102b8596fc7c75e4
# The release closest to the pinned kernel tree (7.1.2); the headers only have to be new enough.
ARG LINUX_VERSION=7.1.2
ARG LINUX_SHA256=37198c93727be247c9fb5309bb86cd5e496c61e5322cd8c4eca9476bb0b5883f

ENV PATH=/opt/llvm/bin:$PATH

# rsync is used by the kernel's headers_install.
RUN apk add --no-cache rsync

# The tarballs live in the same cache mount as the one of the llvm stage, so a rebuilt stage downloads nothing that is already there.
# Builtins need only a few directories of the LLVM sources.
# Installed into clang's resource directory, where it finds the builtins for this target by itself.
RUN --mount=type=cache,id=pdx213-llvm-src,target=/src,sharing=locked \
    set -eu; \
    fetch() { echo "$3  $1" | sha256sum -c - >/dev/null 2>&1 || { curl -fsSL -o "$1" "$2"; echo "$3  $1" | sha256sum -c -; }; }; \
    fetch /src/llvm-project-${LLVM_VERSION}.src.tar.xz "https://github.com/llvm/llvm-project/releases/download/llvmorg-${LLVM_VERSION}/llvm-project-${LLVM_VERSION}.src.tar.xz" "${LLVM_SHA256}"; \
    mkdir /tmp/llvm; \
    tar -xJf /src/llvm-project-${LLVM_VERSION}.src.tar.xz -C /tmp/llvm --strip-components=1 \
        "llvm-project-${LLVM_VERSION}.src/compiler-rt" "llvm-project-${LLVM_VERSION}.src/cmake" \
        "llvm-project-${LLVM_VERSION}.src/llvm/cmake" "llvm-project-${LLVM_VERSION}.src/third-party/siphash"; \
    cmake -S /tmp/llvm/compiler-rt/lib/builtins -B /tmp/rt -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_ASM_COMPILER=clang \
        -DCMAKE_C_COMPILER_TARGET=aarch64-linux-musl -DCMAKE_CXX_COMPILER_TARGET=aarch64-linux-musl -DCMAKE_ASM_COMPILER_TARGET=aarch64-linux-musl \
        -DCMAKE_AR=/opt/llvm/bin/llvm-ar -DCMAKE_RANLIB=/opt/llvm/bin/llvm-ranlib -DCMAKE_NM=/opt/llvm/bin/llvm-nm \
        -DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY \
        -DCOMPILER_RT_DEFAULT_TARGET_ONLY=ON -DLLVM_ENABLE_PER_TARGET_RUNTIME_DIR=ON \
        -DCOMPILER_RT_INSTALL_PATH="$(clang -print-resource-dir)"; \
    cmake --build /tmp/rt; \
    cmake --install /tmp/rt; \
    rm -rf /tmp/rt /tmp/llvm

# musl links its own libc.so; the long double helpers come from the builtins.
RUN --mount=type=cache,id=pdx213-llvm-src,target=/src,sharing=locked \
    set -eu; \
    fetch() { echo "$3  $1" | sha256sum -c - >/dev/null 2>&1 || { curl -fsSL -o "$1" "$2"; echo "$3  $1" | sha256sum -c -; }; }; \
    fetch /src/musl-${MUSL_VERSION}.tar.gz "https://musl.libc.org/releases/musl-${MUSL_VERSION}.tar.gz" "${MUSL_SHA256}"; \
    mkdir /tmp/musl; \
    tar -xzf /src/musl-${MUSL_VERSION}.tar.gz -C /tmp/musl --strip-components=1; \
    cd /tmp/musl; \
    CC="clang --target=aarch64-linux-musl -fuse-ld=lld" AR=llvm-ar RANLIB=llvm-ranlib ./configure --target=aarch64 --prefix=/usr --syslibdir=/lib; \
    make -j"$(nproc)" LIBCC="$(clang -print-resource-dir)/lib/aarch64-unknown-linux-musl/libclang_rt.builtins.a"; \
    make DESTDIR=/opt/sysroot install; \
    rm -rf /tmp/musl

RUN --mount=type=cache,id=pdx213-llvm-src,target=/src,sharing=locked \
    set -eu; \
    fetch() { echo "$3  $1" | sha256sum -c - >/dev/null 2>&1 || { curl -fsSL -o "$1" "$2"; echo "$3  $1" | sha256sum -c -; }; }; \
    fetch /src/linux-${LINUX_VERSION}.tar.xz "https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-${LINUX_VERSION}.tar.xz" "${LINUX_SHA256}"; \
    mkdir /tmp/linux; \
    tar -xJf /src/linux-${LINUX_VERSION}.tar.xz -C /tmp/linux --strip-components=1; \
    make -C /tmp/linux ARCH=arm64 LLVM=1 headers_install INSTALL_HDR_PATH=/opt/sysroot/usr; \
    rm -rf /tmp/linux

# The final image: the toolchain plus the host dependencies of the kernel and userland builds.
FROM alpine:3.23

# coreutils provides readlink -m for the kernel's merge_config.sh; build-base stays as the host compiler until the toolchain can build its own host tools.
RUN apk add --no-cache build-base linux-headers flex bison bc openssl-dev elfutils-dev perl python3 bash coreutils diffutils findutils git ca-certificates e2fsprogs e2fsprogs-extra

COPY --from=llvm /opt/llvm /opt/llvm
# The builtins land in clang's resource directory, so that is copied over the one from the llvm stage.
COPY --from=sysroot /opt/llvm/lib/clang /opt/llvm/lib/clang
COPY --from=sysroot /opt/sysroot /opt/sysroot
ENV PATH=/opt/llvm/bin:$PATH

WORKDIR /work
